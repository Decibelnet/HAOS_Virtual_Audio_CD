"""Exclusive, opt-in GStreamer seek benchmark; no playback service or disk PCM."""
import hashlib
import time
from app import Drive, Balanced, SECTOR, GSTREAMER_PROFILES

def targets(tracks):
    selected=[tracks[i] for i in sorted({0,min(4,len(tracks)-1),min(8,len(tracks)-1)})]
    return [(n,s,min(150,e-s)) for n,s,e in selected]

def digest(data):
    return hashlib.sha256(data).hexdigest()

def run(device,mode):
    import gi
    gi.require_version("Gst","1.0")
    from gi.repository import Gst
    Gst.init(None)
    profile=GSTREAMER_PROFILES[mode]
    direct=Drive(device)
    try:
        tracks=list(direct.tracks)
        if any(a[2]!=b[1] or a[0]+1!=b[0] for a,b in zip(tracks,tracks[1:])):
            raise OSError("Benchmark requires contiguous audio tracks")
        cases=targets(tracks)
        reference={}
        for n,pos,count in cases:
            a=direct.sectors(pos,count)
            b=direct.sectors(pos,count)
            reference[n]=(digest(a),a==b)
            print(f"GST_BENCH reference track={n} lsn={pos} sectors={count} sha256={digest(a)} repeat_match={a==b}",flush=True)
    finally:
        direct.close()
    print(f"GST_BENCH mode={mode} profile={profile} Gst={Gst.version_string()} origin={tracks[0][1]}",flush=True)
    baseline={}
    for method in ("accurate_time","flush_time","track","initial_preroll"):
        reader=None
        try:
            begun=time.monotonic()
            reader=Balanced(device,tracks[0][1],profile)
            print(f"GST_BENCH method={method} init={time.monotonic()-begun:.3f}s",flush=True)
            g=reader.Gst
            for n,pos,count in (cases[:1] if method=="initial_preroll" else cases):
                begun=time.monotonic()
                if method!="initial_preroll":
                    fmt=g.Format.TIME
                    target=((pos-reader.origin)*g.SECOND+74)//75
                    flags=g.SeekFlags.FLUSH
                    if method=="accurate_time":
                        flags|=g.SeekFlags.ACCURATE
                    elif method=="track":
                        fmt=g.Format.get_by_nick("track")
                        target=n-tracks[0][0]
                    if not reader.pipeline.seek_simple(fmt,flags,target):
                        raise OSError("seek rejected")
                reader.pipeline.set_state(g.State.PLAYING)
                raw=bytearray()
                first=None
                pts=None
                deadline=time.monotonic()+45
                while len(raw)<count*SECTOR:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:
                        raise OSError("sample timeout")
                    sample=reader.sink.emit("try-pull-sample",int(min(2,remaining)*g.SECOND))
                    if sample is None:
                        if reader.sink.get_property("eos"):
                            raise OSError("unexpected EOS")
                        continue
                    buf=sample.get_buffer()
                    if first is None:
                        first=time.monotonic()-begun
                        pts=buf.pts
                    raw.extend(buf.extract_dup(0,buf.get_size()))
                if len(raw)!=count*SECTOR:
                    raise OSError("unexpected PCM length")
                sha=digest(raw)
                if method=="accurate_time":
                    baseline[n]=sha
                ref,stable=reference[n]
                print(f"GST_BENCH method={method} track={n} lsn={pos} first={first:.3f}s total={time.monotonic()-begun:.3f}s pts={pts} sha256={sha} baseline_match={sha==baseline.get(n)} direct_match={sha==ref} direct_repeat_match={stable}",flush=True)
        except Exception as exc:
            print(f"GST_BENCH method={method} ERROR {exc}",flush=True)
        finally:
            if reader is not None:
                reader.close()
    print("GST_BENCH complete; disable benchmark and restart for playback",flush=True)
