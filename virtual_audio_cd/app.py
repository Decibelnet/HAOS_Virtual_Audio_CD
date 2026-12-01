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

SECTOR = 2352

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
            for n in range(first, last+1):
                start = lsn(self.handle,n)
                end = lsn(self.handle,n+1 if n<last else 0xAA)
                if fmt(self.handle,n)==0 and 0<=start<end:
                    self.tracks.append((n,start,end))
            if not self.tracks:
                raise OSError("No audio tracks")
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
    def __init__(self, device, origin):
        import gi
        gi.require_version("Gst","1.0")
        from gi.repository import Gst
        Gst.init(None)
        self.Gst, self.origin = Gst, origin
        self.pipeline = Gst.parse_launch("cdparanoiasrc name=source mode=continuous paranoia-mode=2 ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
        self.pipeline.get_by_name("source").set_property("device",device)
        self.sink = self.pipeline.get_by_name("sink")
        self.next_pos = None
        try:
            self.pipeline.set_state(Gst.State.PAUSED)
            _,state,_ = self.pipeline.get_state(30*Gst.SECOND)
            if state != Gst.State.PAUSED:
                raise OSError("GStreamer preroll failed")
        except BaseException:
            self.close()
            raise
    def sectors(self,pos,count):
        g=self.Gst
        if self.next_pos != pos:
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
                    raise OSError("GStreamer stream ended or failed")
                continue
            buf=sample.get_buffer()
            data.extend(buf.extract_dup(0,buf.get_size()))
        if len(data)!=count*SECTOR:
            raise OSError("Unexpected GStreamer buffer size")
        self.next_pos=pos+count
        return bytes(data)
    def close(self):
        self.pipeline.set_state(self.Gst.State.NULL)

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
    with open("/data/options.json") as f:
        options=json.load(f)
    mode=options.get("reading_mode","fast")
    device="/dev/sr0"
    print(f"Virtual Audio CD 0.1.0 — mode={mode}")
    drive=Drive(device)
    tracks=drive.tracks
    reader=drive
    try:
        if mode=="balanced":
            drive.close()
            reader=Balanced(device,tracks[0][1])
        elif mode!="fast":
            raise ValueError("Invalid reading mode")
        self_test(reader,tracks)
    finally:
        reader.close()
    print("Hardware validation complete. No audio saved; no network service yet.")
    signal.signal(signal.SIGTERM,lambda *_: exit(0))
    while True:
        signal.pause()

if __name__=="__main__":
    main()
