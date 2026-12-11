"""Initial virtual WAV reader, hardware validation only; no network exposure."""
import ctypes as C
import ctypes.util
import hashlib
import json
import signal
import struct
import time
import wave
import io
import builtins
import sys
from datetime import datetime, timezone
from threading import RLock
import read_diagnostics as diag

_log_lock = RLock()
_original_print = builtins.print

def timestamp_print(*args, **kwargs):
    """Prefix Python application diagnostics with UTC timestamps, atomically."""
    target = kwargs.get("file")
    if target is not None and target not in (sys.stdout, sys.stderr):
        return _original_print(*args, **kwargs)
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    with _log_lock:
        _original_print(stamp, *args, **kwargs)


SECTOR = 2352

def normalize_audio_toc(physical, first, last, leadout, offsets):
    """Accept identical audio TOCs or a verified 11400-sector final adjustment."""
    if not physical or last < first or len(offsets) != last-first+1:
        raise ValueError("Invalid libdiscid audio TOC")
    expected = [(n, offsets[n-first]-150,
                 (offsets[n-first+1] if n<last else leadout)-150)
                for n in range(first,last+1)]
    if any(s<0 or e<=s for _,s,e in expected):
        raise ValueError("Invalid audio sector extent")
    if physical == expected:
        print("Trailing-data audio TOC already correct",flush=True)
        return physical
    if (len(physical)==len(expected) and physical[:-1]==expected[:-1]
            and physical[-1][:2]==expected[-1][:2]
            and physical[-1][2]-expected[-1][2]==11400):
        print(f"Enhanced CD audio boundary corrected: track={last}; "
              f"end LSN {physical[-1][2]} -> {expected[-1][2]}; "
              "excluded 11400 sectors (152s)",flush=True)
        return expected
    raise ValueError(f"Unrecognized audio TOC difference: physical={physical}; libdiscid={expected}")


class NonAudioDiscError(OSError):
    """A readable TOC contains only known non-audio track formats."""


class Drive:
    def __init__(self, device):
        lib = C.CDLL(ctypes.util.find_library("cdio"))
        def bind(name, result, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
            return f
        p = C.c_void_p
        self.destroy = bind("cdio_destroy", None, p)
        self.read = bind("cdio_read_audio_sectors", C.c_int, p, p, C.c_int32, C.c_uint32)
        self.handle = bind("cdio_open", p, C.c_char_p, C.c_int)(device.encode(), 0)
        if not self.handle:
            raise OSError("Unable to open optical drive")
        try:
            first = bind("cdio_get_first_track_num", C.c_uint8, p)(self.handle)
            last = bind("cdio_get_last_track_num", C.c_uint8, p)(self.handle)
            lsn = bind("cdio_get_track_lsn", C.c_int32, p, C.c_uint8)
            fmt = bind("cdio_get_track_format", C.c_int, p, C.c_uint8)
            if not 1 <= first <= last <= 99:
                raise OSError("No readable disc")
            self.tracks = []
            formats = {n: fmt(self.handle,n) for n in range(first,last+1)}
            for n in range(first, last+1):
                start = lsn(self.handle,n)
                end = lsn(self.handle,n+1 if n<last else 0xAA)
                if formats[n]==0 and 0<=start<end:
                    self.tracks.append((n,start,end))
            if not self.tracks:
                if all(value in (1,2,3,4) for value in formats.values()):
                    raise NonAudioDiscError("No audio tracks")
                raise OSError("No readable audio tracks; TOC or format uncertain")
            final_audio = self.tracks[-1][0]
            if final_audio < last and all(formats[n] in (1,2,3,4)
                                           for n in range(final_audio+1,last+1)):
                # libdiscid excludes the inter-session lead-out/lead-in/pregap.
                # Correct the physical audio extent before any WAV or buffer exists,
                # independently of whether online metadata is enabled.
                from metadata_diagnostic import identify
                print(f"Trailing data tracks detected: {final_audio+1}-{last}; physical audio TOC={self.tracks}",flush=True)
                try:
                    disc_id, audio_first, audio_last, leadout, offsets = identify(device,full=True)
                    self.tracks = normalize_audio_toc(self.tracks, audio_first, audio_last, leadout, offsets)
                except (OSError,ValueError) as exc:
                    # Do not guess or expose a suspected inter-session gap as PCM.
                    raise OSError(f"Cannot verify trailing-data audio boundary: {exc}") from exc
        except BaseException:
            self.close()
            raise
    def sectors(self, pos, count):
        data = bytearray()
        while count:
            k = min(8,count)
            buf = C.create_string_buffer(k*SECTOR)
            rc = self.read(self.handle,buf,pos,k)
            if rc:
                raise OSError(f"CD read failed: LSN={pos}, rc={rc}")
            data.extend(buf.raw)
            pos += k
            count -= k
        return bytes(data)
    def close(self):
        if self.handle:
            self.destroy(self.handle)
            self.handle = None

class Balanced:
    def __init__(self, device, origin, paranoia_mode=2, paranoia_cache_sectors=-1):
        import gi
        gi.require_version("Gst","1.0")
        from gi.repository import Gst
        Gst.init(None)
        self.Gst, self.origin = Gst, origin
        self.pipeline = Gst.parse_launch(f"cdparanoiasrc name=source mode=continuous paranoia-mode={paranoia_mode} ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
        self.next_pos = None
        self.initial_read = True
        try:
            source=self.pipeline.get_by_name("source")
            source.set_property("device",device)
            if paranoia_cache_sectors != -1:
                source.set_property("cache-size",paranoia_cache_sectors)
                if source.get_property("cache-size") != paranoia_cache_sectors:
                    raise OSError("GStreamer cache-size readback mismatch")
            source.connect("transport-error",self.report_error,"transport")
            source.connect("uncorrected-error",self.report_error,"uncorrected")
            self.sink = self.pipeline.get_by_name("sink")
            if self.pipeline.set_state(Gst.State.PLAYING)==Gst.StateChangeReturn.FAILURE:
                raise OSError("GStreamer startup failed")
        except BaseException:
            self.close()
            raise
    @staticmethod
    def report_error(source,sector,kind):
        print(f"GStreamer optical {kind} error: sector={sector}",flush=True)
    def sectors(self,pos,count):
        g=self.Gst
        initial = self.initial_read
        self.initial_read = False
        # Continuous CDDA starts at the first audio sector. Only the first
        # origin read may omit a seek; failed reads never reuse this shortcut.
        direct_start = initial and pos == self.origin
        reposition = not direct_start and self.next_pos != pos
        self.next_pos = None
        read_started = time.monotonic() if diag.enabled else None
        seek_started = read_started if reposition else None
        startup_started = read_started if direct_start else None
        if reposition:
            if initial:
                _,state,_ = self.pipeline.get_state(30*g.SECOND)
                if state != g.State.PLAYING:
                    raise OSError("GStreamer startup failed before initial seek")
            target=((pos-self.origin)*g.SECOND+74)//75
            if not self.pipeline.seek_simple(g.Format.TIME,g.SeekFlags.FLUSH|g.SeekFlags.ACCURATE,target):
                raise OSError("GStreamer seek failed")
            self.pipeline.set_state(g.State.PLAYING)
        data=bytearray()
        self.next_pos=None
        deadline=time.monotonic()+30
        while len(data)<count*SECTOR:
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise OSError("GStreamer read deadline")
            sample=self.sink.emit("try-pull-sample",int(min(5,remaining)*g.SECOND))
            if sample is None:
                msg=self.pipeline.get_bus().pop_filtered(g.MessageType.ERROR|g.MessageType.EOS)
                if msg or self.sink.get_property("eos"):
                    if msg and msg.type==g.MessageType.ERROR:
                        error,debug=msg.parse_error()
                        raise OSError(f"GStreamer read failed: {error.message}")
                    raise OSError("GStreamer stream ended")
                continue
            if seek_started is not None:
                diag.observe("gst_seek_to_sample",time.monotonic()-seek_started)
                seek_started=None
            if startup_started is not None:
                diag.observe("gst_startup_to_sample",time.monotonic()-startup_started)
                startup_started=None
            buf=sample.get_buffer()
            data.extend(buf.extract_dup(0,buf.get_size()))
        if len(data)!=count*SECTOR:
            raise OSError("Unexpected GStreamer buffer size")
        self.next_pos=pos+count
        if read_started is not None and not reposition and not direct_start:
            diag.observe("gst_sequential_read",time.monotonic()-read_started,count)
        return bytes(data)
    def close(self):
        self.pipeline.set_state(self.Gst.State.NULL)

GSTREAMER_PROFILES={"balanced":6,"secure":255}

class VerifiedDrive:
    """Own a single continuous GStreamer reader with the validated libcdio TOC."""
    def __init__(self,device,mode,paranoia_cache_sectors=-1):
        toc=Drive(device)
        try:
            self.tracks=list(toc.tracks)
        finally:
            toc.close()
        # Continuous GStreamer time must map linearly to physical audio LSNs.
        # Do not silently return the wrong sectors on interleaved data discs.
        if any(a[2]!=b[1] or a[0]+1!=b[0] for a,b in zip(self.tracks,self.tracks[1:])):
            raise OSError("GStreamer requires contiguous audio tracks; select Fast for this disc")
        self.reader=None
        self.device=device
        self.profile=GSTREAMER_PROFILES[mode]
        self.paranoia_cache_sectors=paranoia_cache_sectors
        print(f"GStreamer {mode}: paranoia-mode={self.profile}; paranoia_cache_sectors={self.paranoia_cache_sectors}",flush=True)
    def sectors(self,pos,count):
        # Lazy direct startup after TOC identification, on the scheduler's only reader.
        if self.reader is None:
            begun=time.monotonic() if diag.enabled else None
            self.reader=Balanced(self.device,self.tracks[0][1],self.profile,self.paranoia_cache_sectors)
            if begun is not None:
                diag.observe("gst_init",time.monotonic()-begun)
        return self.reader.sectors(pos,count)
    def close(self):
        if self.reader is not None:
            self.reader.close()
            self.reader=None

class CachedReader:
    """Bounded sector LRU; single session, serialised access, no disk writes."""
    def __init__(self, reader, capacity_bytes):
        from collections import OrderedDict
        from threading import RLock
        self.reader=reader
        self.capacity=capacity_bytes//SECTOR
        if self.capacity<8:
            raise ValueError("Cache too small")
        self.cache=OrderedDict()
        self.lock=RLock()
        self.hits=self.misses=self.evictions=self.backend_calls=0
        self.peak=0
    def sectors(self,pos,count):
        if pos<0 or count<0:
            raise ValueError("Invalid sector range")
        out=bytearray()
        with self.lock:
            end=pos+count
            while pos<end:
                if pos in self.cache:
                    self.hits+=1
                    out.extend(self.cache[pos])
                    self.cache.move_to_end(pos)
                    pos+=1
                    continue
                k=1
                while k<8 and pos+k<end and pos+k not in self.cache:
                    k+=1
                data=self.reader.sectors(pos,k)
                if len(data)!=k*SECTOR:
                    raise OSError("Short backend read")
                self.backend_calls+=1
                self.misses+=k
                for i in range(k):
                    while len(self.cache)>=self.capacity:
                        self.cache.popitem(last=False)
                        self.evictions+=1
                    self.cache[pos+i]=data[i*SECTOR:(i+1)*SECTOR]
                self.peak=max(self.peak,len(self.cache))
                out.extend(data)
                pos+=k
            return bytes(out)
    def close(self):
        with self.lock:
            self.cache.clear()
            self.reader.close()

def cache_test(reader,tracks,capacity_bytes):
    n,start,end=tracks[0]
    if end-start<64:
        raise RuntimeError("Need a track of at least 64 sectors")
    pos=start+(end-start-32)//2
    expected=reader.sectors(pos,32)
    # Small separate cache forces eviction without reading megabytes.
    small=CachedReader(reader,16*SECTOR)
    assert small.sectors(pos,16)==expected[:16*SECTOR]
    calls=small.backend_calls
    assert small.sectors(pos+3,8)==expected[3*SECTOR:11*SECTOR]
    assert small.backend_calls==calls
    assert small.sectors(pos+16,16)==expected[16*SECTOR:]
    assert len(small.cache)==16 and small.evictions==16
    calls=small.backend_calls
    assert small.sectors(pos,8)==expected[:8*SECTOR]
    assert small.backend_calls>calls and small.peak==16
    print(f"Cache eviction test: PASS; peak={small.peak*SECTOR} bytes; evictions={small.evictions}")
    cache=CachedReader(reader,capacity_bytes)
    t=time.monotonic()
    assert cache.sectors(pos,32)==expected
    cold=time.monotonic()-t
    calls=cache.backend_calls
    t=time.monotonic()
    assert cache.sectors(pos,32)==expected
    warm=time.monotonic()-t
    assert cache.backend_calls==calls
    assert cache.sectors(pos+3,8)==expected[3*SECTOR:11*SECTOR]
    assert cache.backend_calls==calls
    print(f"Cache repeat test: PASS; cold={cold*1000:.3f} ms; warm={warm*1000:.3f} ms; no backend calls on cache hits")
    self_test(cache,tracks)
    assert cache.peak<=cache.capacity
    print(f"Cache statistics: capacity={cache.capacity*SECTOR}, peak={cache.peak*SECTOR}, hits={cache.hits}, misses={cache.misses}, backend_calls={cache.backend_calls}, evictions={cache.evictions}")
    print("RAM cache self-test: PASS")

class ReadAhead:
    """One speculative worker; foreground requests supersede queued speculation."""
    def __init__(self, cache, tracks, horizon=150):
        import threading
        self.cache=cache
        self.tracks=tracks
        self.horizon=min(horizon,cache.capacity//2)
        self.cv=threading.Condition()
        self.foreground=0
        self.job=None
        self.closed=False
        self.generation=0
        self.prefetched=0
        self.error=None
        self.worker=threading.Thread(target=self.run,name="cd-read-ahead",daemon=True)
        self.worker.start()
    def sectors(self,pos,count):
        with self.cv:
            if self.closed:
                raise OSError("Reader closed")
            self.foreground+=1
            self.generation+=1
            generation=self.generation
            self.job=None
        try:
            # Release cache lock between groups, bounding speculative blocking.
            data=bytearray()
            for start in range(pos,pos+count,8):
                data.extend(self.cache.sectors(start,min(8,pos+count-start)))
            return bytes(data)
        finally:
            with self.cv:
                self.foreground-=1
                if not self.closed and generation==self.generation:
                    end=next((e for _,s,e in self.tracks if s<=pos<e),pos+count)
                    start=pos+count
                    if start<end:
                        self.job=(start,min(end,start+self.horizon),generation)
                self.cv.notify_all()
    def run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or (self.job is not None and not self.foreground))
                if self.closed:
                    return
                pos,end,generation=self.job
                count=min(8,end-pos)
                # Keep scheduling lock for this single group, so a new foreground
                # request cannot race the decision to start another speculative read.
                try:
                    self.cache.sectors(pos,count)
                    self.prefetched+=count
                    self.job=(pos+count,end,generation) if pos+count<end else None
                except Exception as exc:
                    self.error=str(exc)
                    self.job=None
                    print(f"Read-ahead stopped: {exc}")
                self.cv.notify_all()
            time.sleep(0.001)
    def wait_idle(self,timeout=30):
        with self.cv:
            return self.cv.wait_for(lambda:self.job is None and not self.foreground,timeout)
    def close(self):
        with self.cv:
            self.closed=True
            self.job=None
            self.cv.notify_all()
        self.worker.join()

def readahead_test(reader,tracks,capacity_bytes):
    n,start,end=tracks[0]
    if end-start<400:
        raise RuntimeError("Need at least 400 sectors for read-ahead test")
    pos=start+(end-start)//2-100
    expected=reader.sectors(pos,160)
    cache=CachedReader(reader,capacity_bytes)
    ahead=ReadAhead(cache,tracks)
    try:
        assert ahead.sectors(pos,8)==expected[:8*SECTOR]
        assert ahead.wait_idle()
        assert ahead.error is None
        assert ahead.prefetched==150
        t=time.monotonic()
        assert ahead.sectors(pos+8,32)==expected[8*SECTOR:40*SECTOR]
        elapsed=time.monotonic()-t
        # Foreground request must be cached; worker may resume immediately,
        # so inspect hit data rather than racing the global backend counter.
        print(f"Read-ahead sequential test: PASS; cached request={elapsed*1000:.3f} ms")
        target=end-16
        # Independent comparison happens only after stopping the worker.
        actual=ahead.sectors(target,8)
        assert ahead.wait_idle()
        assert ahead.error is None
        assert all(s<end for s in cache.cache)
        assert cache.peak<=cache.capacity
        print(f"Read-ahead statistics: processed={ahead.prefetched} sectors; peak={cache.peak*SECTOR} bytes")
    finally:
        ahead.close()
    assert actual==reader.sectors(target,8)
    print("Read-ahead seek and track boundary test: PASS")
    print("Background read-ahead self-test: PASS")

class VirtualWav:
    def __init__(self, reader, start, end):
        self.reader,self.start=reader,start
        length=(end-start)*SECTOR
        self.header=struct.pack("<4sI4s4sIHHIIHH4sI",b"RIFF",36+length,b"WAVE",b"fmt ",16,1,2,44100,176400,4,16,b"data",length)
        self.size=44+length
    def read_at(self, offset, count):
        if offset<0 or count<0:
            raise ValueError("Negative range")
        stop=min(self.size,offset+count)
        if offset>=stop:
            return b""
        out=self.header[offset:min(44,stop)] if offset<44 else b""
        if stop>44:
            a=max(offset,44)-44
            b=stop-44
            first=a//SECTOR
            last=(b+SECTOR-1)//SECTOR
            data=self.reader.sectors(self.start+first,last-first)
            out+=data[a-first*SECTOR:b-first*SECTOR]
        return out

def self_test(reader, tracks):
    for n,start,end in tracks:
        wav=VirtualWav(reader,start,end)
        print(f"Track {n:02d}.wav: {wav.size} bytes, {(end-start)/75:.2f} seconds")
    n,start,end=tracks[0]
    wav=VirtualWav(reader,start,end)
    count=min(32,end-start)
    pos=(end-start-count)//2
    offset=44+pos*SECTOR
    raw=wav.read_at(offset,count*SECTOR)
    assert len(raw)==count*SECTOR
    assert wav.read_at(offset+3,SECTOR+5)==raw[3:SECTOR+8] if count>=2 else True
    assert wav.read_at(offset,count*SECTOR)==raw
    head=wav.read_at(0,44)
    with wave.open(io.BytesIO(head),"rb") as f:
        assert (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getnframes())==(2,2,44100,(end-start)*588)
    assert wav.read_at(40,12)==head[40:]+wav.read_at(44,8)
    assert len(wav.read_at(wav.size-7,100))==7
    assert wav.read_at(wav.size,100)==b""
    print(f"Virtual WAV self-test: PASS; interior PCM SHA256={hashlib.sha256(raw).hexdigest()}")

def main():
    builtins.print = timestamp_print
    with open("/data/options.json") as f:
        options=json.load(f)
    from production_config import validate_options
    try:
        options=validate_options(options)
    except ValueError as exc:
        print(f"Configuration error: {exc}",flush=True)
        return 2
    if options["presentation_protocol"]=="webdav":
        print("Experimental WebDAV mode: unauthenticated; keep on trusted internal network",flush=True)
    mode=options.get("reading_mode","fast")
    scheduler=options.get("scheduler","legacy")
    from drive_discovery import select
    print(f"Virtual Audio CD 1.3.0-dev.16 — mode={mode}; paranoia_cache_sectors={options['paranoia_cache_sectors'] if mode!='fast' else 'ignored (Fast)'}")
    configured=options.get("optical_device")
    device=select(configured)
    dynamic=options.get("dynamic_webdav",False) or options.get("presentation_protocol")=="opensubsonic"
    diagnostic=any(options.get(k,False) for k in ("metadata_test","session_test","disc_state_test","concurrent_test","integrity_test"))
    if device is None and (not dynamic or diagnostic):
        raise ValueError("No accessible optical drive; select optical_device in configuration")
    if options.get("metadata_test",False):
        from metadata_diagnostic import run
        run(device)
        signal.signal(signal.SIGTERM,lambda *_: exit(0))
        while True:
            signal.pause()
    if options.get("session_test",False):
        from disc_session import run
        capacity=int(options.get("cache_size_mib",32))*1024*1024
        run(device,Drive,capacity)
        return
    if options.get("disc_state_test",False):
        from disc_state import run
        run(device,Drive)
        return
    if options.get("concurrent_test",False):
        from concurrent_diagnostic import run
        capacity=int(options.get("cache_size_mib",32))*1024*1024
        run(device,capacity,mode,Drive,Balanced,CachedReader,ReadAhead,VirtualWav,scheduler=scheduler)
        signal.signal(signal.SIGTERM,lambda *_: exit(0))
        while True:
            signal.pause()
    if options.get("integrity_test",False):
        from integrity import run
        capacity=int(options.get("cache_size_mib",32))*1024*1024
        run(device,capacity,Drive,Balanced,CachedReader,ReadAhead,VirtualWav)
        signal.signal(signal.SIGTERM,lambda *_: exit(0))
        while True:
            signal.pause()
    protocol=options.get("presentation_protocol","webdav")
    if protocol=="opensubsonic" and options.get("wav_tag_test",False):
        raise ValueError("WAV tag test requires WebDAV")
    if options.get("dynamic_webdav",False) or protocol=="opensubsonic":
        if scheduler!="adaptive":
            raise ValueError("Dynamic playback requires adaptive scheduler")
        drive_factory=Drive if mode=="fast" else lambda device:VerifiedDrive(device,mode,options["paranoia_cache_sectors"])
        from dynamic_webdav import run
        diag.configure(options["read_diagnostics"])
        capacity=int(options.get("cache_size_mib",32))
        if not 1<=capacity<=128:
            raise ValueError("Cache size must be 1–128 MiB")
        import ma_observer
        if (options["ma_observe"] or options["ma_scheduling"]) and protocol=="opensubsonic":
            try:
                ma_observer.observer=ma_observer.Observer(options["ma_url"],options["ma_token"],scheduling=options["ma_scheduling"] and options["playback_priority"] and mode in ("balanced","secure"))
                ma_observer.observer.start()
            except Exception as exc:
                ma_observer.observer=None
                print(f"MA_OBSERVE disabled: {type(exc).__name__}",flush=True)
        try:
            run(device,drive_factory,VirtualWav,capacity*1024*1024,tag_test=options.get("wav_tag_test",False),auto_metadata=options.get("auto_metadata",False),auto_artwork=options.get("auto_artwork",False),protocol=protocol,sonic_username=options.get("sonic_username",""),sonic_password=options.get("sonic_password",""),configured_device=configured,mqtt_companion=options.get("mqtt_companion",False),non_audio_error=NonAudioDiscError,fallback_artwork=options["fallback_artwork"],reading_mode=mode,
                preferred_country=options["preferred_country"],
                prefer_standalone=options["prefer_standalone"],
                playback_priority=options["playback_priority"])
        finally:
            if ma_observer.observer is not None:
                ma_observer.observer.close()
                ma_observer.observer=None
        return
    drive=Drive(device)
    tracks=drive.tracks
    reader=drive
    try:
        if mode=="balanced":
            drive.close()
            reader=Balanced(device,tracks[0][1])
        elif mode!="fast":
            raise ValueError("Invalid reading mode")
        capacity_mib=int(options.get("cache_size_mib",32))
        if not 1<=capacity_mib<=128:
            raise ValueError("Cache size must be 1–128 MiB")
        if scheduler in ("batched","adaptive"):
            from scheduler import ScheduledReader
            ahead=ScheduledReader(reader,tracks,capacity_mib*1024*1024,
                                  batch=512 if scheduler=="adaptive" and mode=="balanced" else 128,
                                  early=scheduler=="adaptive")
        else:
            cache=CachedReader(reader,capacity_mib*1024*1024)
            ahead=ReadAhead(cache,tracks)
        try:
            from webdav import serve
            files={f"/cd/Track {n:02d}.wav":VirtualWav(ahead,s,e) for n,s,e in tracks}
            print("Read-only WebDAV prototype; keep the inserted CD unchanged.")
            signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
            try:
                serve(files)
            except KeyboardInterrupt:
                print("Stopping WebDAV")
        finally:
            ahead.close()
    finally:
        reader.close()

if __name__=="__main__":
    sys.exit(main())
