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

        # Read identical contiguous ranges with different request sizes.
        # Rotate the order across disjoint windows to reduce cache bias.
        import statistics
        # Probe the transfer ceiling independently of the sustained tests.
        _, probe_start, probe_end = max(tracks, key=lambda track: track[2]-track[1])
        probe_pos = probe_start + (probe_end-probe_start)//2
        reference = b"".join(sample("Limit reference", probe_pos+i, 8)[1] for i in range(0, 64, 8))
        for size in (32, 40, 48, 50, 52, 53, 56, 64):
            buf = ctypes.create_string_buffer(size*2352)
            ctypes.memset(buf, 0xA5, len(buf))
            t = time.monotonic()
            rc = read(handle, buf, probe_pos, size)
            elapsed = time.monotonic()-t
            match = rc == 0 and buf.raw == reference[:len(buf)]
            print(f"Transfer probe: sectors={size}, bytes={len(buf)}, rc={rc}, elapsed={elapsed:.3f} s, {'EXACT MATCH' if match else 'REJECTED' if rc else 'PCM MISMATCH'}")
            # Confirm normal small reads still work after each large request.
            if sample("Recovery check", probe_pos, 8)[1] != reference[:8*2352]:
                raise RuntimeError("Recovery PCM mismatch")
        sizes = (8, 16, 32)
        window = 3840  # 51.2 seconds of audio per run
        n, s, e = max(tracks, key=lambda track: track[2]-track[1])
        if e-s < window*3+150:
            raise RuntimeError("No sufficiently long audio track for throughput test")
        results = {size: [] for size in sizes}
        for trial, base in enumerate((s+75, s+75+window, s+75+2*window)):
            expected = None
            order = sizes[trial:]+sizes[:trial]
            for size in order:
                digest = hashlib.sha256()
                timings = []
                total_bytes = 0
                print(f"Throughput trial {trial+1}: track={n}, LSN={base}, block={size}", flush=True)
                wall_start = time.monotonic()
                failed = False
                for pos in range(base, base+window, size):
                    count = min(size, base+window-pos)
                    buf = ctypes.create_string_buffer(count*2352)
                    ctypes.memset(buf, 0xA5, len(buf))
                    t = time.monotonic()
                    rc = read(handle, buf, pos, count)
                    timings.append(time.monotonic()-t)
                    if rc != 0 or buf.raw == b"\xa5"*len(buf):
                        print(f"Throughput read failed: size={size}, LSN={pos}, rc={rc}")
                        failed = True
                        break
                    digest.update(buf.raw)
                    total_bytes += len(buf)
                if failed:
                    continue
                elapsed = time.monotonic()-wall_start
                checksum = digest.hexdigest()
                if expected is None:
                    expected = checksum
                elif checksum != expected:
                    raise RuntimeError(f"Throughput PCM mismatch for block size {size}")
                speed = total_bytes / elapsed / 176400
                results[size].append(speed)
                ordered = sorted(timings)
                p95 = ordered[math.ceil(.95*len(ordered))-1]
                print(f"  PASS bytes={total_bytes}, wall={elapsed:.3f} s, speed={speed:.2f}x, median_read={statistics.median(timings)*1000:.1f} ms, p95={p95*1000:.1f} ms, max={max(timings)*1000:.1f} ms, SHA256={checksum}")
        for size, speeds in results.items():
            if not speeds:
                print(f"Block {size}: no successful trials")
                continue
            print(f"Block {size}: median={statistics.median(speeds):.2f}x, min={min(speeds):.2f}x, max={max(speeds):.2f}x")
        print("Sequential throughput comparison: " + ("PASS" if all(len(v)==3 for v in results.values()) else "INCOMPLETE"))
    finally:
        close(handle)

if "--direct-read" in sys.argv:
    direct_read()
    sys.exit(0)

print("Audio CD Benchmark 0.1.9 — environment and direct read probe")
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
    print(f"Direct libcdio smoke test: FAIL ({exc})")
print("Probe complete. Audio read into RAM only; no audio files saved. Stop the app when finished.")
signal.signal(signal.SIGTERM, lambda *_: exit(0))
while True:
    signal.pause()
