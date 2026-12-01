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
            t = time.monotonic()
            rc = read(handle, buf, pos, count)
            elapsed = time.monotonic()-t
            if rc != 0:
                raise RuntimeError(f"{label}: read returned {rc}")
            digest = hashlib.sha256(buf.raw).hexdigest()
            print(f"{label}: PASS LSN={pos}, bytes={len(buf.raw)}, elapsed={elapsed:.3f} s, SHA256={digest}")
            return digest
        h1 = sample("First sector", start, 1)
        h2 = sample("Repeat sector", start, 1)
        if h1 != h2:
            raise RuntimeError("Repeated sector mismatch")
        sample("Sequential block", start+1, 32)
        sample("Forward seek", end-32, 32)
        h3 = sample("Backward seek", start, 1)
        if h3 != h1:
            raise RuntimeError("Backward seek mismatch")
        print("Direct libcdio smoke test: PASS")
    finally:
        close(handle)

if "--direct-read" in sys.argv:
    direct_read()
    sys.exit(0)

print("Audio CD Benchmark 0.1.1 — environment and direct read probe")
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
    subprocess.run([sys.executable, __file__, "--direct-read"], timeout=90, check=True)
except (subprocess.SubprocessError, OSError) as exc:
    print(f"Direct libcdio smoke test: FAIL ({exc})")
print("Probe complete. Audio read into RAM only; no audio files saved. Stop the app when finished.")
signal.signal(signal.SIGTERM, lambda *_: exit(0))
while True:
    signal.pause()
