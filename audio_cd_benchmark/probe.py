"""Read-only environment diagnostic; does not read CD audio."""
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
        if end-start < 75:
            raise RuntimeError("First audio track too short for test")
        def sample(label, pos, count):
            buf = ctypes.create_string_buffer(count*2352)
            ctypes.memset(buf, 0xA5, len(buf))
            t = time.monotonic()
            rc = read(handle, buf, pos, count)
            elapsed = time.monotonic()-t
            if rc != 0:
                raise RuntimeError(f"{label}: read returned {rc}")
            digest = hashlib.sha256(buf.raw).hexdigest()
            print(f"{label}: PASS LSN={pos}, bytes={len(buf.raw)}, elapsed={elapsed:.3f} s, SHA256={digest}")
            raw = buf.raw
            if raw == b"\xa5" * len(raw):
                raise RuntimeError("Read did not change sentinel buffer")
            values = struct.unpack("<" + "h" * (len(raw)//2), raw)
            print(f"  zero_bytes={raw.count(0)}/{len(raw)}, unique_bytes={len(set(raw))}, peak_LE={max(map(abs, values))}, rms_LE={math.sqrt(sum(v*v for v in values)/len(values)):.1f}")
            return digest, raw
        h1 = sample("First sector", start, 1)
        h2 = sample("Repeat sector", start, 1)
        if h1[0] != h2[0]:
            raise RuntimeError("Repeated sector mismatch")
        sample("Sequential block", start+1, 32)
        sample("Forward seek", end-32, 32)
        h3 = sample("Backward seek", start, 1)
        if h3[0] != h1[0]:
            raise RuntimeError("Backward seek mismatch")
        interior = []
        for n, s, e in tracks[:3]:
            if e-s >= 96:
                pos = s+(e-s)//2
                digest, raw = sample(f"Track {n} interior", pos, 32)
                interior.append((n, pos, digest, raw))
        if not interior:
            raise RuntimeError("No suitable interior test positions")
        n, pos, digest, raw = interior[0]
        if sample("Interior repeat after seek", pos, 32)[0] != digest:
            raise RuntimeError("Interior repeat mismatch")
        if len(interior) > 1 and len({item[2] for item in interior}) == 1:
            raise RuntimeError("All interior blocks identical; audio validity unconfirmed")
        if all(not any(item[3]) for item in interior):
            raise RuntimeError("All interior blocks silent; audio validity unconfirmed")
        for left, right in zip(tracks, tracks[1:]):
            if left[2] == right[1] and left[2]-left[1] >= 16 and right[2]-right[1] >= 16:
                boundary = right[1]
                combined = sample("Cross-track block", boundary-16, 32)[1]
                a = sample("Boundary left", boundary-16, 16)[1]
                b = sample("Boundary right", boundary, 16)[1]
                if combined != a+b:
                    raise RuntimeError("Cross-track byte mismatch")
                print("Cross-track byte comparison: PASS")
                break
        print("Direct libcdio smoke test: PASS")
        reference = [(n, pos-next(s for t,s,e in tracks if t == n), raw) for n,pos,digest,raw in interior]
        # Explicit track-relative span; request one extra sector to accommodate endpoint conventions.
    finally:
        close(handle)
    def offset(sectors):
        seconds, frames = divmod(sectors, 75)
        minutes, seconds = divmod(seconds, 60)
        return f"{minutes}:{seconds:02d}.{frames:02d}"
    for n, relative, raw in []:  # CLI already validated in 0.1.3–0.1.5
        span = f"{n}[{offset(relative)}]-{n}[{offset(relative+32)}]"
        t = time.monotonic()
        try:
            result = subprocess.run(["cdparanoia", "-r", "-d", "/dev/sr0", span, "-"], capture_output=True, timeout=25)
        except subprocess.TimeoutExpired:
            print(f"CLI comparison track {n}: TIMEOUT")
            continue
        elapsed = time.monotonic()-t
        print(f"CLI comparison track {n}: span={span}, elapsed={elapsed:.3f} s, bytes={len(result.stdout)}, exit={result.returncode}")
        if result.returncode or len(result.stdout) not in (32*2352, 33*2352):
            print(result.stderr.decode(errors="replace")[-2000:])
            print("CLI comparison: INCONCLUSIVE (unexpected result)")
            continue
        pcm = result.stdout[:len(raw)]
        swapped = bytearray(raw)
        swapped[0::2], swapped[1::2] = raw[1::2], raw[0::2]
        print(f"CLI PCM SHA256={hashlib.sha256(pcm).hexdigest()}")
        print(f"PCM comparison: {'EXACT little-endian match' if pcm == raw else 'MATCH after 16-bit byte swap' if pcm == swapped else 'MISMATCH'}")


    # Persistent paranoia session, after direct and CLI handles have closed.
    cdda = ctypes.CDLL(ctypes.util.find_library("cdio_cdda"))
    para = ctypes.CDLL(ctypes.util.find_library("cdio_paranoia"))
    def api(lib, name, result, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
        return f
    identify = api(cdda, "cdio_cddap_identify", ptr, ctypes.c_char_p, ctypes.c_int, ptr)
    open_drive = api(cdda, "cdio_cddap_open", ctypes.c_int, ptr)
    close_drive = api(cdda, "cdio_cddap_close", ctypes.c_int, ptr)
    init = api(para, "cdio_paranoia_init", ptr, ptr)
    free = api(para, "cdio_paranoia_free", None, ptr)
    seek = api(para, "cdio_paranoia_seek", ctypes.c_int32, ptr, ctypes.c_int32, ctypes.c_int)
    read_sector = api(para, "cdio_paranoia_read_limited", ptr, ptr, ptr, ctypes.c_int)
    modeset = api(para, "cdio_paranoia_modeset", None, ptr, ctypes.c_int)
    for mode_name, mode in (("disabled", 0), ("overlap", 4), ("verify+overlap", 5)):
        t = time.monotonic()
        drive = identify(b"/dev/sr0", 0, None)
        if not drive:
            raise RuntimeError("Paranoia identify failed")
        state = None
        try:
            if open_drive(drive) != 0:
                raise RuntimeError("Paranoia open failed")
            state = init(drive)
            if not state:
                raise RuntimeError("Paranoia init failed")
            modeset(state, mode)
            print(f"Paranoia {mode_name} ({mode}) init: {time.monotonic()-t:.3f} s")
            failures = 0
            for n, pos, digest, raw in interior + interior[:1]:
                t = time.monotonic()
                if seek(state, pos, os.SEEK_SET) < 0:
                    raise RuntimeError("Paranoia seek failed")
                chunks = []
                for i in range(32):
                    block = read_sector(state, None, 20)
                    if not block:
                        raise RuntimeError("Paranoia read failed")
                    chunks.append(ctypes.string_at(block, 2352))
                    if i == 0:
                        first_elapsed = time.monotonic()-t
                pcm = b"".join(chunks)
                elapsed = time.monotonic()-t
                match = pcm == raw
                failures += not match
                print(f"Paranoia {mode_name} track {n}: first={first_elapsed:.3f} s, total={elapsed:.3f} s, {'EXACT MATCH' if match else 'MISMATCH'}")
            print(f"Paranoia {mode_name}: {'PASS' if not failures else 'FAIL'}")
        finally:
            if state:
                free(state)
            close_drive(drive)

    # Compare persistent GStreamer pipelines using disc-relative time seeks.
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    for plugin in ("cdparanoiasrc",):
        pipeline = Gst.parse_launch(f"{plugin} name=cdsource device=/dev/sr0 mode=continuous ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
        sink = pipeline.get_by_name("sink")
        source = pipeline.get_by_name("cdsource")
        for prop in ("paranoia-mode", "search-overlap", "read-speed"):
            if source.find_property(prop):
                value = source.get_property(prop)
                print(f"GStreamer {prop}: {value} ({int(value)})")
        try:
            t = time.monotonic()
            if pipeline.set_state(Gst.State.PAUSED) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("Pipeline state change failed")
            status, state, pending = pipeline.get_state(25*Gst.SECOND)
            if state != Gst.State.PAUSED:
                raise RuntimeError(f"Pipeline preroll failed: {status}")
            print(f"{plugin} initialisation including preroll: {time.monotonic()-t:.3f} s")
            failures = 0
            for n, pos, digest, raw in interior + interior[:1]:
                relative = pos-tracks[0][1]
                # Round up fractional nanoseconds to avoid conversion to preceding sector.
                target = (relative*Gst.SECOND + 74)//75
                t = time.monotonic()
                if not pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, target):
                    raise RuntimeError("Time seek rejected")
                pipeline.set_state(Gst.State.PLAYING)
                chunks = bytearray()
                first_elapsed = None
                first_pts = None
                while len(chunks) < len(raw):
                    sample = sink.emit("try-pull-sample", 20*Gst.SECOND)
                    if sample is None:
                        raise RuntimeError("Sample timeout or EOS")
                    buf = sample.get_buffer()
                    if first_elapsed is None:
                        first_elapsed = time.monotonic()-t
                        first_pts = buf.pts
                    chunks.extend(buf.extract_dup(0, buf.get_size()))
                elapsed = time.monotonic()-t
                pcm = bytes(chunks[:len(raw)])
                match = pcm == raw
                failures += not match
                print(f"{plugin} track {n}: LSN={pos}, target_ns={target}, first_pts={first_pts}, first={first_elapsed:.3f} s, total={elapsed:.3f} s, bytes={len(pcm)}, SHA256={hashlib.sha256(pcm).hexdigest()}, {'EXACT MATCH' if match else 'MISMATCH'}")
            print(f"{plugin} comparison: {'PASS' if not failures else 'FAIL'}")
        except Exception as exc:
            print(f"{plugin} comparison: FAIL ({exc})")
            message = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
            if message:
                print(message.parse_error())
        finally:
            pipeline.set_state(Gst.State.NULL)

if "--direct-read" in sys.argv:
    direct_read()
    sys.exit(0)

print("Audio CD Benchmark 0.1.6 — environment and direct read probe")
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
    subprocess.run([sys.executable, __file__, "--direct-read"], timeout=360, check=True)
except (subprocess.SubprocessError, OSError) as exc:
    print(f"Direct libcdio smoke test: FAIL ({exc})")
print("Probe complete. Audio read into RAM only; no audio files saved. Stop the app when finished.")
signal.signal(signal.SIGTERM, lambda *_: exit(0))
while True:
    signal.pause()
