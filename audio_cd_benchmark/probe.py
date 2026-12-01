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

print("Audio CD Benchmark 0.1.0 — environment probe")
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
print("Probe complete. No audio extracted. Stop the app when finished.")
signal.signal(signal.SIGTERM, lambda *_: exit(0))
while True:
    signal.pause()
