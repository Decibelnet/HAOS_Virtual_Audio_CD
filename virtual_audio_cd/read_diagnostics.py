"""Opt-in cumulative playback timing; bounded state, no audio or credentials."""
import threading
import time

enabled = False
_lock = threading.Lock()
_stats = {}
_active = 0
_peak = 0
_last = 0.0

def configure(value):
    global enabled, _active, _peak, _last
    with _lock:
        enabled = bool(value)
        _stats.clear()
        _active = _peak = 0
        _last = time.monotonic()
    if enabled:
        print("READ_DIAG enabled; cumulative timing, seconds and sectors", flush=True)

def observe(name, seconds=0.0, units=0):
    if not enabled:
        return
    with _lock:
        n, total, maximum, amount = _stats.get(name, (0, 0.0, 0.0, 0))
        _stats[name] = (n+1, total+seconds, max(maximum, seconds), amount+units)

def snapshot():
    with _lock:
        return dict(_stats), _active, _peak

def report(force=False):
    global _last
    if not enabled:
        return
    with _lock:
        now = time.monotonic()
        if not force and now-_last < 5:
            return
        _last = now
        stats, active, peak = dict(_stats), _active, _peak
    parts = []
    for key, (n, total, maximum, units) in sorted(stats.items()):
        if key == "queue_depth":
            parts.append(f"{key}: samples={n} max_pending={int(maximum)}")
        else:
            parts.append(f"{key}: n={n} total={total:.3f}s max={maximum:.3f}s units={units}")
    hits = stats.get("cache_hit", (0, 0, 0, 0))[3]
    misses = stats.get("cache_miss", (0, 0, 0, 0))[3]
    ratio = 100*hits/(hits+misses) if hits+misses else 0
    reads = stats.get("backend_read", (0, 0, 0, 0))
    rate = reads[3]/reads[1] if reads[1] else 0
    print(f"READ_DIAG active={active} peak={peak} full_request_hit_pct={ratio:.1f} backend_sectors_per_s={rate:.1f}; " + "; ".join(parts), flush=True)

def stream_started():
    global _active, _peak
    if enabled:
        with _lock:
            _active += 1
            _peak = max(_peak, _active)
        observe("stream_started")

def stream_ended():
    global _active
    if enabled:
        with _lock:
            _active -= 1
        observe("stream_ended")
        report()
