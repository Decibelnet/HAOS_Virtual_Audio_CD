"""Read-only CD diagnostic and sequential throughput benchmark."""
import ctypes
import ctypes.util
import os
import platform
import stat
import subprocess
import signal

def check(label, command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        print(f"{label}: {'PASS' if result.returncode == 0 else 'FAIL'}")
        if result.returncode:
            print(result.stderr.strip())
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"{label}: FAIL ({exc})")


# Direct libcdio smoke test, isolated in a subprocess with a timeout.
import sys
import time
import hashlib
import struct
import math

def direct_read():
    lib = ctypes.CDLL(ctypes.util.find_library("cdio"))
    def bind(name, restype, *argtypes):
        fn = getattr(lib, name)
        fn.restype = restype
        fn.argtypes = argtypes
        return fn
    ptr = ctypes.c_void_p
    op = bind("cdio_open", ptr, ctypes.c_char_p, ctypes.c_int)
    close = bind("cdio_destroy", None, ptr)
    first = bind("cdio_get_first_track_num", ctypes.c_uint8, ptr)
    last = bind("cdio_get_last_track_num", ctypes.c_uint8, ptr)
    lsn = bind("cdio_get_track_lsn", ctypes.c_int32, ptr, ctypes.c_uint8)
    fmt = bind("cdio_get_track_format", ctypes.c_int, ptr, ctypes.c_uint8)
    read = bind("cdio_read_audio_sectors", ctypes.c_int, ptr, ptr, ctypes.c_int32, ctypes.c_uint32)
    t = time.monotonic()
    handle = op(b"/dev/sr0", 0)
    print(f"libcdio open: {time.monotonic()-t:.3f} s")
    if not handle:
        raise RuntimeError("cdio_open failed")
    try:
        t = time.monotonic()
        a, b = first(handle), last(handle)
        if not 1 <= a <= b <= 99:
            raise RuntimeError(f"Invalid TOC: {a}..{b}")
        tracks = []
        for n in range(a, b+1):
            start = lsn(handle, n)
            end = lsn(handle, n+1 if n < b else 0xAA)
            kind = fmt(handle, n)
            print(f"Track {n}: start={start}, end={end}, format={kind}")
            if kind == 0 and 0 <= start < end:
                tracks.append((n, start, end))
        print(f"TOC: {time.monotonic()-t:.3f} s")
        if not tracks:
            raise RuntimeError("No audio tracks")
        n, start, end = tracks[0]
        # Compare full contiguous windows on clean or difficult media.
        # Retain failures as observations rather than aborting the comparison.
        windows = []
        for n,s,e in tracks[:3]:
            count = min(750, e-s)
            if count >= 32:
                windows.append((n, s+(e-s-count)//2, count))
        if not windows:
            raise RuntimeError("No suitable audio windows")
        direct = {}
        for n,pos,count in windows:
            for trial in range(2):
                # Move away before repeat; not a guarantee of cache eviction.
                other = next((s for _,s,e in tracks if abs(s-pos)>750), tracks[0][1])
                scratch = ctypes.create_string_buffer(2352)
                read(handle,scratch,other,1)
                t = time.monotonic()
                data = bytearray()
                errors = 0
                for l in range(pos,pos+count,8):
                    k=min(8,pos+count-l)
                    buf=ctypes.create_string_buffer(k*2352)
                    rc=read(handle,buf,l,k)
                    if rc:
                        errors+=1
                        print(f"Direct read error: track={n}, LSN={l}, sectors={k}, rc={rc}")
                        break
                    data.extend(buf.raw)
                elapsed=time.monotonic()-t
                pcm=bytes(data) if not errors else None
                direct[n,trial]=pcm
                print(f"Direct track={n}, trial={trial+1}, LSN={pos}, sectors={count}, elapsed={elapsed:.3f} s, bytes={len(data)}, errors={errors}, SHA256={hashlib.sha256(data).hexdigest() if pcm is not None else 'INCOMPLETE'}")
            a,b=direct[n,0],direct[n,1]
            print(f"Direct repeat track={n}: {'EXACT MATCH' if a is not None and a==b else 'INCONCLUSIVE' if a is None or b is None else 'MISMATCH'}")
    finally:
        close(handle)
    import gi
    gi.require_version("Gst","1.0")
    from gi.repository import Gst
    Gst.init(None)
    for mode in (2, 4, 5):
        pipeline=Gst.parse_launch("cdparanoiasrc name=cdsource device=/dev/sr0 mode=continuous ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
        sink=pipeline.get_by_name("sink")
        source=pipeline.get_by_name("cdsource")
        try:
            source.set_property("paranoia-mode",mode)
            t=time.monotonic()
            pipeline.set_state(Gst.State.PAUSED)
            status,state,pending=pipeline.get_state(30*Gst.SECOND)
            if state != Gst.State.PAUSED:
                raise RuntimeError(f"Preroll failed: {status}")
            print(f"GStreamer mode={mode} init={time.monotonic()-t:.3f} s")
            for n,pos,count in windows:
                target=((pos-tracks[0][1])*Gst.SECOND+74)//75
                t=time.monotonic()
                if not pipeline.seek_simple(Gst.Format.TIME,Gst.SeekFlags.FLUSH|Gst.SeekFlags.ACCURATE,target):
                    raise RuntimeError("Seek rejected")
                pipeline.set_state(Gst.State.PLAYING)
                data=bytearray()
                first=None
                wanted=count*2352
                deadline=t+90
                reason="complete"
                while len(data)<wanted:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:
                        reason="90-second window deadline"
                        break
                    item=sink.emit("try-pull-sample",int(min(5,remaining)*Gst.SECOND))
                    if item is None:
                        message=pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
                        if message is not None:
                            reason=str(message.parse_error()) if message.type==Gst.MessageType.ERROR else "EOS"
                            break
                        if sink.get_property("eos"):
                            reason="appsink EOS"
                            break
                        print(f"GStreamer mode={mode}, track={n}: waiting, elapsed={time.monotonic()-t:.1f} s, bytes={len(data)}/{wanted}")
                        continue
                    if first is None:
                        first=time.monotonic()-t
                    buf=item.get_buffer()
                    data.extend(buf.extract_dup(0,buf.get_size()))
                elapsed=time.monotonic()-t
                pcm=bytes(data[:wanted])
                complete=len(pcm)==wanted
                comparisons=[("MATCH" if pcm==direct[n,i] else "MISMATCH") if complete and direct[n,i] is not None else "INCONCLUSIVE" for i in range(2)]
                print(f"GStreamer mode={mode}, track={n}, first={first if first is None else round(first,3)}, reason={reason}, elapsed={elapsed:.3f} s, bytes={len(pcm)}/{wanted}, SHA256={hashlib.sha256(pcm).hexdigest() if complete else 'INCOMPLETE'}, direct1={comparisons[0]}, direct2={comparisons[1]}")
                if not complete:
                    print(f"GStreamer mode={mode}: incomplete window; skipping remaining windows for this mode")
                    break
        except Exception as exc:
            print(f"GStreamer mode={mode}: FAIL ({exc})")
        finally:
            pipeline.set_state(Gst.State.NULL)
    print("Media comparison complete; matching hashes establish agreement, not independently verified accuracy.")

if "--direct-read" in sys.argv:
    direct_read()
    sys.exit(0)

print("Audio CD Benchmark 0.2.1 — media comparison probe")
print(f"Architecture: {platform.machine()}")
for path in ("/dev/sr0", "/dev/sg1"):
    try:
        info = os.stat(path)
        print(f"{path}: present; {'block' if stat.S_ISBLK(info.st_mode) else 'character' if stat.S_ISCHR(info.st_mode) else 'other'}; mode={oct(stat.S_IMODE(info.st_mode))}")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        os.close(fd)
        print(f"{path}: read-only open PASS")
    except OSError as exc:
        print(f"{path}: FAIL ({exc})")

for name in ("cdio", "cdio_cdda", "cdio_paranoia"):
    try:
        library = ctypes.util.find_library(name)
        if not library:
            raise RuntimeError("library not found")
        ctypes.CDLL(library)
        print(f"{name}: PASS ({library})")
    except (OSError, RuntimeError) as exc:
        print(f"{name}: FAIL ({exc})")

check("cdparanoia CLI", ["cdparanoia", "-V"])
for plugin in ("cdparanoiasrc", "cdiocddasrc", "appsink"):
    check(plugin, ["gst-inspect-1.0", plugin])
try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    print("Python GStreamer bindings: PASS", Gst.version_string())
except Exception as exc:
    print(f"Python GStreamer bindings: FAIL ({exc})")
try:
    subprocess.run([sys.executable, __file__, "--direct-read"], timeout=900, check=True)
except (subprocess.SubprocessError, OSError) as exc:
    print(f"Media comparison subprocess: FAIL ({exc})")
print("Probe complete. Audio read into RAM only; no audio files saved. Stop the app when finished.")
signal.signal(signal.SIGTERM, lambda *_: exit(0))
while True:
    signal.pause()
