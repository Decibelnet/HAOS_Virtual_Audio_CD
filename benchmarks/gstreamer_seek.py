"""Standalone, read-only GStreamer CD benchmark. Run with VACD stopped."""
import argparse
import hashlib
import time
import sys
sys.path.insert(0,"/app")
from app import Drive, SECTOR

def digest(data):
    return hashlib.sha256(data).hexdigest()

def samples(pipeline,sink,Gst,count):
    data=bytearray()
    first=None
    begun=time.monotonic()
    while len(data)<count*SECTOR:
        remaining=30-(time.monotonic()-begun)
        if remaining<=0:
            raise OSError("sample deadline")
        sample=sink.emit("try-pull-sample",int(min(1,remaining)*Gst.SECOND))
        if sample is None:
            msg=pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR|Gst.MessageType.EOS)
            if msg or sink.get_property("eos"):
                raise OSError("pipeline error or EOS")
            continue
        if first is None:
            first=time.monotonic()
        buf=sample.get_buffer()
        data.extend(buf.extract_dup(0,buf.get_size()))
    if len(data)!=count*SECTOR:
        raise OSError(f"unexpected sample length {len(data)}")
    return bytes(data),first-begun,time.monotonic()-begun

def run(device,profile,repeats):
    import gi
    gi.require_version("Gst","1.0")
    from gi.repository import Gst
    Gst.init(None)
    count=750
    direct=Drive(device)
    try:
        tracks=list(direct.tracks)
        if any(a[2]!=b[1] or a[0]+1!=b[0] for a,b in zip(tracks,tracks[1:])):
            raise ValueError("contiguous audio tracks required")
        chosen=[tracks[i] for i in sorted({0,min(4,len(tracks)-1),min(8,len(tracks)-1)})]
        windows=[(n,s,min(count,e-s)) for n,s,e in chosen]
        # Include an interior seek, not just track boundaries.
        n,s,e=chosen[-1]
        if e-s>count+150:
            windows.append((n,s+150,count))
        refs={}
        for n,pos,k in windows:
            a=direct.sectors(pos,k)
            b=direct.sectors(pos,k)
            if a!=b:
                raise OSError(f"unstable direct reference at LSN {pos}")
            refs[pos]=a
            print(f"REFERENCE track={n} lsn={pos} sectors={k} sha256={digest(a)}",flush=True)
    finally:
        direct.close()
    origin=tracks[0][1]
    print(f"GSTREAMER {Gst.version_string()} profile={profile} origin={origin} repeats={repeats}",flush=True)
    failures=0
    for trial in range(repeats):
        # Rotate order to reduce systematic warm-drive bias.
        methods=["control","direct_play","flush_only","track_format"]
        methods=methods[trial%4:]+methods[:trial%4]
        for method in methods:
            pipeline=None
            try:
                t=time.monotonic()
                pipeline=Gst.parse_launch(f"cdparanoiasrc name=source mode=continuous paranoia-mode={profile} ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
                source=pipeline.get_by_name("source")
                source.set_property("device",device)
                sink=pipeline.get_by_name("sink")
                errors=[]
                for signal in ("transport-error","uncorrected-error"):
                    source.connect(signal,lambda src,sector,kind:errors.append((kind,sector)),signal)
                if method=="direct_play":
                    pipeline.set_state(Gst.State.PLAYING)
                else:
                    pipeline.set_state(Gst.State.PAUSED)
                    _,state,_=pipeline.get_state(30*Gst.SECOND)
                    if state!=Gst.State.PAUSED:
                        raise OSError("preroll failed")
                init=time.monotonic()-t
                print(f"METHOD trial={trial+1} name={method} init={init:.3f}s",flush=True)
                for index,(n,pos,k) in enumerate(windows):
                    if method=="track_format" and pos!=next(s for tn,s,e in tracks if tn==n):
                        print("SKIP track_format interior offset",flush=True)
                        continue
                    started=time.monotonic()
                    if not (method=="direct_play" and index==0):
                        flags=Gst.SeekFlags.FLUSH
                        if method!="flush_only":
                            flags|=Gst.SeekFlags.ACCURATE
                        fmt=Gst.Format.TIME
                        target=((pos-origin)*Gst.SECOND+74)//75
                        if method=="track_format":
                            fmt=Gst.Format.get_by_nick("track")
                            if fmt==Gst.Format.UNDEFINED:
                                print("UNSUPPORTED track format",flush=True)
                                break
                            target=n-tracks[0][0]
                        if not pipeline.seek_simple(fmt,flags,target):
                            print(f"UNSUPPORTED seek method={method} lsn={pos}",flush=True)
                            break
                        pipeline.set_state(Gst.State.PLAYING)
                    elapsed_before_pull=time.monotonic()-started
                    data,first,total=samples(pipeline,sink,Gst,k)
                    match=data==refs[pos] and not errors
                    if not match:
                        failures+=1
                    print(f"RESULT trial={trial+1} method={method} track={n} lsn={pos} first={elapsed_before_pull+first:.3f}s total={elapsed_before_pull+total:.3f}s sectors={k} sha256={digest(data)} match={match} optical_errors={len(errors)}",flush=True)
            except Exception as exc:
                failures+=1
                print(f"ERROR trial={trial+1} method={method}: {exc}",flush=True)
            finally:
                if pipeline is not None:
                    pipeline.set_state(Gst.State.NULL)
    print(f"BENCHMARK COMPLETE mismatches_or_errors={failures}",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--device",default="/dev/sr0")
    parser.add_argument("--profile",type=int,choices=(6,255),default=6)
    parser.add_argument("--repeats",type=int,choices=range(1,5),default=2)
    args=parser.parse_args()
    run(args.device,args.profile,args.repeats)
