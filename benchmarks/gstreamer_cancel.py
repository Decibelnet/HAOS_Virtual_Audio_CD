"""Standalone CDDA cancellation benchmark; exclusive drive access required."""
import argparse
import hashlib
import sys
import threading
import time
import signal
sys.path.insert(0, "/app")
from app import Drive, SECTOR

def sha(data):
    return hashlib.sha256(data).hexdigest()

def run(device, profile, repeats):
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    clock = time.monotonic
    direct = Drive(device)
    try:
        tracks = direct.tracks
        if len(tracks) < 5 or any(a[2] != b[1] or a[0]+1 != b[0] for a,b in zip(tracks,tracks[1:])):
            raise ValueError("Need at least five contiguous audio tracks")
        origin = tracks[0][1]
        target = tracks[4][1]
        count = 750
        if tracks[4][2]-target < count*2 or tracks[0][2]-origin < 4500:
            raise ValueError("Tracks too short for benchmark")
        ref = direct.sectors(target,count*2)
        if ref != direct.sectors(target,count*2):
            raise OSError("Unstable direct reference")
        print(f"REFERENCE target={target} sectors={count*2} sha256={sha(ref)}",flush=True)
    finally:
        direct.close()
    print(f"GSTREAMER {Gst.version_string()} profile={profile} origin={origin}",flush=True)
    methods=["control","cooperative_flush","concurrent_flush","reset"]
    failures=0
    inconclusive=0
    for trial in range(repeats):
        for method in methods[trial%4:]+methods[:trial%4]:
            p=None
            worker=None
            errors=[]
            # Hard watchdog: a native optical call can block beyond Python's deadlines.
            # Exit the entire temporary container rather than open a second drive owner.
            def watchdog():
                print(f"WATCHDOG trial={trial+1} method={method}: native operation exceeded 150s",flush=True)
                import os
                os._exit(124)
            timer=threading.Timer(150,watchdog)
            timer.daemon=True
            timer.start()
            try:
                def create():
                    pipeline=Gst.parse_launch(f"cdparanoiasrc name=source mode=continuous paranoia-mode={profile} ! audio/x-raw,format=S16LE,rate=44100,channels=2 ! appsink name=sink sync=false max-buffers=1 drop=false")
                    source=pipeline.get_by_name("source")
                    source.set_property("device",device)
                    for kind in ("transport-error","uncorrected-error"):
                        source.connect(kind,lambda src,sector,k:errors.append((k,sector)),kind)
                    return pipeline,pipeline.get_by_name("sink")
                def start(pipeline):
                    if pipeline.set_state(Gst.State.PLAYING)==Gst.StateChangeReturn.FAILURE:
                        raise OSError("PLAYING failed")
                def check(pipeline,sink):
                    msg=pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR|Gst.MessageType.EOS)
                    if msg or sink.get_property("eos"):
                        raise OSError("pipeline error or EOS")
                def pull(pipeline,sink,seconds=30):
                    deadline=clock()+seconds
                    while clock()<deadline:
                        sample=sink.emit("try-pull-sample",int(min(.1,max(0,deadline-clock()))*Gst.SECOND))
                        if sample is not None:
                            return sample
                        check(pipeline,sink)
                    raise OSError("sample deadline")
                def pcm(sample):
                    buf=sample.get_buffer()
                    return buf.extract_dup(0,buf.get_size())
                def seek(pipeline):
                    if not pipeline.seek_simple(Gst.Format.TIME,Gst.SeekFlags.FLUSH|Gst.SeekFlags.ACCURATE,((target-origin)*Gst.SECOND+74)//75):
                        raise OSError("accurate seek failed")
                p,sink=create()
                start(p)
                # Drain at least 128 sectors, then detect a genuinely empty appsink.
                consumed=0
                deadline=clock()+45
                while consumed<128*SECTOR:
                    consumed+=len(pcm(pull(p,sink)))
                while clock()<deadline and consumed<4500*SECTOR:
                    sample=sink.emit("try-pull-sample",int(.1*Gst.SECOND))
                    if sample is None:
                        check(p,sink)
                        break
                    consumed+=len(pcm(sample))
                else:
                    inconclusive+=1
                    print(f"NO_STALL trial={trial+1} method={method} consumed_sectors={consumed/SECTOR:.0f}",flush=True)
                    continue
                trigger=clock()
                print(f"TRIGGER trial={trial+1} method={method} consumed_sectors={consumed/SECTOR:.0f} empty_poll=0.100s",flush=True)
                pending={}
                wait=0.0
                reset=0.0
                if method=="control":
                    pull(p,sink)
                    wait=clock()-trigger
                elif method=="cooperative_flush":
                    # Model cancellation arriving at the beginning of a short poll.
                    sink.emit("try-pull-sample",int(.1*Gst.SECOND))
                    wait=clock()-trigger
                elif method=="concurrent_flush":
                    ready=threading.Event()
                    def old_pull():
                        try:
                            ready.set()
                            pending["sample"]=sink.emit("try-pull-sample",5*Gst.SECOND)
                        except Exception as exc:
                            pending["error"]=str(exc)
                        finally:
                            pending["ended"]=clock()
                    worker=threading.Thread(target=old_pull,daemon=True)
                    worker.start()
                    if not ready.wait(1):
                        raise OSError("old pull did not start")
                elif method=="reset":
                    if p.set_state(Gst.State.NULL)==Gst.StateChangeReturn.FAILURE:
                        raise OSError("NULL transition failed")
                    _,state,_=p.get_state(30*Gst.SECOND)
                    if state!=Gst.State.NULL:
                        raise OSError("old pipeline not closed")
                    p=None
                    p,sink=create()
                    start(p)
                    _,state,_=p.get_state(30*Gst.SECOND)
                    if state!=Gst.State.PLAYING:
                        raise OSError("replacement pipeline not playing")
                    reset=clock()-trigger
                seek_start=clock()
                seek(p)
                seek_elapsed=clock()-seek_start
                if worker is not None:
                    worker.join(10)
                    if worker.is_alive():
                        raise OSError("old pull still active after seek")
                    worker=None
                    if "error" in pending:
                        raise OSError(pending["error"])
                    print(f"OLD_PULL returned_sample={pending.get('sample') is not None} ended_after={pending['ended']-trigger:.3f}s",flush=True)
                # Never feed an abandoned consumer's sample into the new request.
                # If concurrent pull steals new PCM, integrity will fail, by design.
                data=bytearray()
                first=None
                split=None
                deadline=clock()+45
                while len(data)<count*2*SECTOR:
                    sample=pull(p,sink,max(.001,deadline-clock()))
                    if first is None:
                        first=clock()-trigger
                    data.extend(pcm(sample))
                    if split is None and len(data)>=count*SECTOR:
                        split=clock()-trigger
                    if clock()>deadline:
                        raise OSError("replacement read deadline")
                elapsed=clock()-trigger
                match=bytes(data)==ref and not errors
                if not match:
                    failures+=1
                print(f"RESULT trial={trial+1} method={method} wait={wait:.3f}s reset={reset:.3f}s seek_call={seek_elapsed:.3f}s first={first:.3f}s first750={split:.3f}s total1500={elapsed:.3f}s bytes={len(data)} sha256={sha(data)} match={match} optical_errors={len(errors)}",flush=True)
            except Exception as exc:
                failures+=1
                print(f"ERROR trial={trial+1} method={method}: {exc}",flush=True)
            finally:
                if p is not None:
                    p.set_state(Gst.State.NULL)
                if worker is not None:
                    worker.join(10)
                    if worker.is_alive():
                        raise RuntimeError("old pull still alive; abort benchmark")
                timer.cancel()
    print(f"BENCHMARK COMPLETE failures={failures} no_stall={inconclusive}",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--device",default="/dev/sr0")
    parser.add_argument("--profile",type=int,choices=(6,255),default=255)
    parser.add_argument("--repeats",type=int,choices=range(1,5),default=2)
    args=parser.parse_args()
    run(args.device,args.profile,args.repeats)
