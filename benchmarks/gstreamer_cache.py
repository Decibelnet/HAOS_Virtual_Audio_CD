"""Standalone GStreamer cache-model benchmark. VACD must be stopped."""
import argparse
import hashlib
import os
import sys
import threading
import time
sys.path.insert(0, "/app")
from app import Drive, SECTOR

def run(device,modes,caches,repeats):
    import gi
    gi.require_version("Gst","1.0")
    from gi.repository import Gst
    Gst.init(None)
    d=Drive(device)
    try:
        tracks=list(d.tracks)
        if len(tracks)<9 or any(a[2]!=b[1] or a[0]+1!=b[0] for a,b in zip(tracks,tracks[1:])):
            raise ValueError("Need at least nine contiguous audio tracks")
        origin=tracks[0][1]
        windows=[("startup",origin,3000),("track5",tracks[4][1],1500),
                 ("track9",tracks[8][1],1500),("interior",tracks[8][1]+150,750),
                 ("backward",origin,750)]
        refs={}
        for name,pos,count in windows:
            if not any(s<=pos and pos+count<=e for n,s,e in tracks):
                raise ValueError(f"Window outside track: {name}")
            data=d.sectors(pos,count)
            if data!=d.sectors(pos,count):
                raise OSError(f"Unstable reference {name}")
            refs[name]=data
            print(f"REFERENCE {name} lsn={pos} sectors={count} sha256={hashlib.sha256(data).hexdigest()}",flush=True)
    finally:
        d.close()
    print(f"GSTREAMER {Gst.version_string()} origin={origin}",flush=True)
    configs=[(mode,cache) for mode in modes for cache in caches]
    failures=0
    comparisons=0
    for trial in range(repeats):
        order=configs if trial%2==0 else list(reversed(configs))
        for mode,cache in order:
            p=None
            def watchdog():
                print(f"WATCHDOG trial={trial+1} mode={mode} cache={cache}",flush=True)
                os._exit(124)
            timer=threading.Timer(240,watchdog)
            timer.daemon=True
            timer.start()
            try:
                begun=time.monotonic()
                p=Gst.parse_launch(f"cdparanoiasrc name=source mode=continuous paranoia-mode={mode} ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
                source=p.get_by_name("source")
                sink=p.get_by_name("sink")
                source.set_property("device",device)
                default=source.get_property("cache-size")
                source.set_property("cache-size",cache)
                actual=source.get_property("cache-size")
                if actual!=cache:
                    raise OSError(f"Unexpected cache-size readback {actual}")
                errors=[]
                for kind in ("transport-error","uncorrected-error"):
                    source.connect(kind,lambda src,sector,k:errors.append((k,sector)),kind)
                if p.set_state(Gst.State.PLAYING)==Gst.StateChangeReturn.FAILURE:
                    raise OSError("PLAYING failed")
                init=time.monotonic()-begun
                print(f"METHOD trial={trial+1} mode={mode} cache={cache} default={default} property_readback={actual} init={init:.3f}s",flush=True)
                for name,pos,count in windows:
                    error_start=len(errors)
                    t=time.monotonic()
                    if name!="startup":
                        if not p.seek_simple(Gst.Format.TIME,Gst.SeekFlags.FLUSH|Gst.SeekFlags.ACCURATE,((pos-origin)*Gst.SECOND+74)//75):
                            raise OSError("accurate seek failed")
                    seek=time.monotonic()-t
                    data=bytearray()
                    first=None
                    max_stall=0.
                    while len(data)<count*SECTOR:
                        pull_start=time.monotonic()
                        deadline=pull_start+30
                        while True:
                            sample=sink.emit("try-pull-sample",int(.1*Gst.SECOND))
                            if sample is not None:
                                break
                            msg=p.get_bus().pop_filtered(Gst.MessageType.ERROR|Gst.MessageType.EOS)
                            if msg or sink.get_property("eos") or time.monotonic()>=deadline:
                                raise OSError("pipeline error, EOS or sample deadline")
                        now=time.monotonic()
                        gap=now-pull_start
                        lsn=pos+len(data)//SECTOR
                        if first is None:
                            first=now-t
                        else:
                            max_stall=max(max_stall,gap)
                        if gap>=.5:
                            print(f"STALL mode={mode} cache={cache} window={name} lsn={lsn} wait={gap:.3f}s",flush=True)
                        buf=sample.get_buffer()
                        data.extend(buf.extract_dup(0,buf.get_size()))
                    total=time.monotonic()-t
                    match=bytes(data)==refs[name]
                    optical=len(errors)-error_start
                    comparisons+=1
                    if not match or optical:
                        failures+=1
                    print(f"RESULT trial={trial+1} mode={mode} cache={cache} window={name} seek={seek:.3f}s first={first:.3f}s total={total:.3f}s max_subsequent_stall={max_stall:.3f}s sectors_per_s={count/total:.1f} match={match} optical_errors={optical} sha256={hashlib.sha256(data).hexdigest()}",flush=True)
                if errors:
                    print(f"OPTICAL_EVENTS {errors}",flush=True)
            except Exception as exc:
                failures+=1
                print(f"ERROR trial={trial+1} mode={mode} cache={cache}: {exc}",flush=True)
            finally:
                if p is not None:
                    p.set_state(Gst.State.NULL)
                timer.cancel()
    print(f"BENCHMARK COMPLETE comparisons={comparisons} failures={failures}",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--device",default="/dev/sr0")
    parser.add_argument("--modes",type=int,nargs="+",choices=(6,255),default=[6,255])
    parser.add_argument("--caches",type=int,nargs="+",choices=(-1,1200,900,600,300),default=[-1,300])
    parser.add_argument("--repeats",type=int,choices=range(1,5),default=2)
    args=parser.parse_args()
    run(args.device,args.modes,args.caches,args.repeats)
