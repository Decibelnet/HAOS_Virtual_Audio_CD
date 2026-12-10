"""Physical recovery-window sweep using dev.13 production scheduler and registry.
Explicit synthetic request lifecycle, disjoint PCM delivery ranges, simulated consumer.
No production changes. Requires Leonard Cohen test disc or compatible track length.
"""
import argparse, hashlib, inspect, json, os, sys, threading, time
sys.path.insert(0,"/app")
import scheduler
import read_diagnostics as diag
from app import Drive, VerifiedDrive, Balanced, SECTOR
from webdav import StreamInference

def estimated_reserve(sectors,first_delivery,now,margin=1.0):
    """Conservative clock from first delivered PCM, no consumer information."""
    if first_delivery is None:
        return 0.0
    return max(0.0,sectors/75-max(0.0,now-first_delivery)-margin)

def reserve_band(seconds):
    return 0 if seconds<8 else 1 if seconds<15 else 2

def candidate(window):
    src=inspect.getsource(scheduler.ScheduledReader)
    old="minimum=max(self.batch,min(512,self.capacity//2))"
    if src.count(old)!=1: raise RuntimeError("Expected dev.13 preferred-window anchor")
    src=src.replace(old,f"minimum=max(self.batch,min({window},self.capacity//2))")
    ns=dict(vars(scheduler))
    exec(compile(src,"<recovery window candidate>","exec"),ns)
    return ns["ScheduledReader"]

def trial(device,tracks,refs,starts,limits,policy,rep,experiment,seconds):
    reader=drive=None
    workers=[]
    roles=list(starts)
    stop=threading.Event()
    disconnected={k:threading.Event() for k in roles}
    cv=threading.Condition()
    delivered={k:0 for k in roles}
    consumed={k:0.0 for k in roles}
    first_delivery={k:None for k in roles}
    estimator_rows=[]
    waits={k:[] for k in roles}
    hashes={k:hashlib.sha256() for k in roles}
    errors=[]
    optical=[]
    phases=[]
    handovers=[]
    original=Balanced.report_error
    def report(src,sector,kind):
        optical.append((kind,sector))
        original(src,sector,kind)
    Balanced.report_error=staticmethod(report)
    timer=threading.Timer(360,lambda:(print("WATCHDOG",flush=True),os._exit(124)))
    timer.daemon=True
    timer.start()
    try:
        diag.configure(True)
        drive=VerifiedDrive(device,"balanced",300)
        if list(drive.tracks)!=tracks: raise OSError("TOC changed")
        reader=experiment(drive,tracks,64*1024*1024,early=True,adaptive=True)
        reader.sectors(tracks[0][1],512)
        if not reader.wait_idle(60): raise OSError("Warmup timeout")
        current=[None]
        registry=StreamInference()
        tokens={}
        _,track_start,track_end=next(t for t in tracks if t[0]==2)
        header=44
        size=header+(track_end-track_start)*SECTOR
        def prefer(role):
            if role is not None:
                offset=header+(starts[role]-track_start)*SECTOR
                if role!="original":
                    probe,_,_=registry.begin("test",track_start,"ma",0,size-1,size,header,time.monotonic(),True)
                    registry.finish(probe)
                token,reason,_=registry.begin("test",track_start,"ma",offset,size-1,size,header,time.monotonic(),True)
                if role!="original" and reason!="distant_same_track_seek":
                    raise RuntimeError("Failed synthetic seek inference: "+reason)
                tokens[role]=token
            with cv:
                current[0]=role
                handovers.append(dict(role=role,selected=tokens.get(role),at=round(time.monotonic()-origin,3)))
                cv.notify_all()
        def publish_reserve():
            pass  # production registry computes live clock at dispatch
        def producer(role):
            try:
                with scheduler.stream_disconnect_check(disconnected[role].is_set,(registry,tokens[role])):
                    while delivered[role]<limits[role] and not stop.is_set() and not disconnected[role].is_set():
                        with cv:
                            cv.wait_for(lambda:stop.is_set() or disconnected[role].is_set() or current[0]!=role or delivered[role]-consumed[role]<4500)
                        if stop.is_set() or disconnected[role].is_set(): break
                        offset=delivered[role]
                        n=min(28,limits[role]-offset)
                        t=time.monotonic()
                        raw=reader.sectors(starts[role]+offset,n)
                        elapsed=time.monotonic()-t
                        if raw!=refs[role][offset*SECTOR:(offset+n)*SECTOR]:
                            raise RuntimeError("PCM mismatch "+role)
                        hashes[role].update(raw)
                        with cv:
                            waits[role].append(elapsed)
                            delivered[role]+=n
                            if first_delivery[role] is None:
                                first_delivery[role]=time.monotonic()
                            registry.delivered(tokens[role],header+(starts[role]-track_start+offset)*SECTOR,n*SECTOR,time.monotonic())
                            cv.notify_all()
            except (ConnectionResetError,OSError) as exc:
                if not disconnected[role].is_set() and not stop.is_set():
                    errors.append(repr(exc))
                    stop.set()
            except Exception as exc:
                errors.append(repr(exc))
                stop.set()
            finally:
                registry.finish(tokens[role])
                with cv: cv.notify_all()
        def launch(role):
            w=threading.Thread(target=producer,args=(role,),name=role,daemon=True)
            workers.append(w)
            w.start()
            return w
        def play(role,duration):
            begun=time.monotonic()
            with cv:
                initial=dict(delivered)
                cv.wait_for(lambda:stop.is_set() or delivered[role]>=150,15)
                ready=time.monotonic()-begun
                ok=delivered[role]>=150 and ready<=15.05 and not errors
                samples=[[0,round(delivered[role]/75,3)]]
                estimates=[]
                def compare(t):
                    actual=max(0.,delivered[role]-consumed[role])/75
                    estimate=estimated_reserve(delivered[role],first_delivery[role],time.monotonic())
                    estimates.append((t,actual,estimate))
                compare(0.0)
            missing=0.
            events=0
            starved=False
            start=prev=time.monotonic()
            next_sample=1.
            if ok:
                while prev<start+duration and not stop.is_set():
                    time.sleep(.1)
                    now=min(time.monotonic(),start+duration)
                    need=(now-prev)*75
                    prev=now
                    with cv:
                        take=min(need,max(0,delivered[role]-consumed[role]))
                        consumed[role]+=take
                        publish_reserve()
                        missing+=need-take
                        empty=need-take>1e-6
                        events+=int(empty and not starved)
                        starved=empty
                        compare(now-start)
                        if now-start>=next_sample or now>=start+duration:
                            samples.append([round(now-start,3),round(max(0,delivered[role]-consumed[role])/75,3)])
                            next_sample+=1
                        cv.notify_all()
            else:
                # Retain the competing producer even on readiness timeout.
                # Give the same workload phase duration before next seek.
                stop.wait(duration)
            with cv:
                progress={k:round((delivered[k]-initial[k])/75,3) for k in roles}
            row=dict(role=role,ready_s=round(ready,3),ready_pass=ok,played_s=round(consumed[role]/75,3),
                     dropout_s=round(missing/75,3) if ok else None,underruns=events,progress_audio_s=progress,
                     minimum_sampled_buffer_s=min(x[1] for x in samples))
            phases.append(row)
            differences=[est-actual for _,actual,est in estimates]
            comparison=dict(role=role,samples=len(estimates),
                max_overestimate_s=round(max(0.,max(differences)),4),
                max_underestimate_s=round(max(0.,-min(differences)),4),
                mean_absolute_error_s=round(sum(abs(x) for x in differences)/len(differences),4),
                optimistic_band_samples=sum(reserve_band(e)>reserve_band(a) for _,a,e in estimates),
                conservative_band_samples=sum(reserve_band(e)<reserve_band(a) for _,a,e in estimates),
                matching_band_samples=sum(reserve_band(e)==reserve_band(a) for _,a,e in estimates),
                readiness_pass=ok)
            estimator_rows.append(comparison)
            print("ESTIMATE "+json.dumps(dict(trial=rep,policy=policy,**comparison,
                trace=[[round(t,3),round(a,3),round(e,3)] for i,(t,a,e) in enumerate(estimates) if i%10==0 or i==len(estimates)-1])),flush=True)
            print("BUFFER "+json.dumps(dict(trial=rep,policy=policy,role=role,samples=samples)),flush=True)
            print("PHASE "+json.dumps(row),flush=True)
        origin=time.monotonic()
        prefer("original")
        launch("original")
        time.sleep(8)
        before=diag.snapshot()[0]
        prefer("seek1")
        launch("seek1")
        play("seek1",30)
        prefer("seek2")
        second=launch("seek2")
        play("seek2",seconds)
        # Model departure of the newest request. Do not restore old priority.
        disconnected["seek2"].set()
        prefer(None)
        second.join(30)
        if second.is_alive(): raise OSError("Preferred producer did not terminate")
        with cv: after_disconnect=dict(delivered)
        stop.wait(12)
        with cv:
            cleanup_progress={k:round((delivered[k]-after_disconnect[k])/75,3) for k in ("original","seek1")}
            stop.set()
            cv.notify_all()
        for w in workers: w.join(30)
        if any(w.is_alive() for w in workers): raise OSError("Worker timeout")
        if errors: raise OSError(str(errors))
        if not reader.wait_idle(60): raise OSError("Scheduler drain timeout")
        after=diag.snapshot()[0]
        def delta(key,i):
            return after.get(key,(0,0,0,0))[i]-before.get(key,(0,0,0,0))[i]
        matches={k:delivered[k]>0 and hashes[k].digest()==hashlib.sha256(refs[k][:delivered[k]*SECTOR]).digest() for k in roles}
        integrity=all(matches.values()) and not optical and reader.peak<=reader.capacity
        print("RESULT "+json.dumps(dict(trial=rep,policy=policy,integrity=integrity,phases=phases,
            handovers=handovers,estimator=estimator_rows,preferred_cleared=not registry.preferred,
            cleanup_progress_audio_s=cleanup_progress,hash_matches=matches,
            max_wait_s={k:round(max(waits[k],default=0),3) for k in roles},
            delivered_sectors=delivered,verified_bytes=sum(delivered.values())*SECTOR,
            seeks=delta("gst_seek_to_sample",0),seek_time_s=round(delta("gst_seek_to_sample",1),3),
            priority_dispatches=delta("playback_priority_dispatch",0),preferred_dispatches=delta("playback_priority_dispatch",3),forced_windows=delta("reserve_window",0),forced_window_sectors=delta("reserve_window",3),peak_cache=reader.peak,optical_errors=len(optical))),flush=True)
        return integrity
    finally:
        stop.set()
        with cv: cv.notify_all()
        if reader is not None: reader.close()
        for w in workers: w.join(5)
        if drive is not None: drive.close()
        Balanced.report_error=staticmethod(original)
        timer.cancel()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device",default="/dev/sr0")
    p.add_argument("--seconds",type=int,choices=(60,90),default=60)
    p.add_argument("--repeats",type=int,choices=(1,2),default=2)
    a=p.parse_args()
    experiments={str(n):candidate(n) for n in (512,768,1024)}
    d=Drive(a.device)
    refs={}
    try:
        tracks=list(d.tracks)
        _,start,end=next(t for t in tracks if t[0]==2)
        # Gaps >=1024 sectors also exclude speculative window overlap.
        starts={"original":start,"seek1":start+320*75,"seek2":start+150*75}
        limits={"original":10000,"seek1":min(10000,end-starts["seek1"]),"seek2":11500}
        spans=sorted((starts[k],starts[k]+limits[k]) for k in starts)
        if any(b+1024>c for (_,b),(c,_) in zip(spans,spans[1:])):
            raise ValueError("Insufficient separation")
        print("DISJOINT_RANGES",spans,flush=True)
        for k,s in starts.items():
            n=limits[k]
            if s+n>end: raise ValueError("Track too short")
            raw=d.sectors(s,n)
            if len(raw)!=n*SECTOR or raw!=d.sectors(s,n): raise OSError("Unstable reference "+k)
            refs[k]=raw
            print("REFERENCE",k,s,n,hashlib.sha256(raw).hexdigest(),flush=True)
    finally:
        d.close()
    failures=0
    for rep in range(1,a.repeats+1):
        for policy in (("512","768","1024") if rep==1 else ("1024","768","512")):
            print("BEGIN",rep,policy,flush=True)
            try:
                failures+=not trial(a.device,tracks,refs,starts,limits,policy,rep,experiments[policy],a.seconds)
            except Exception as e:
                failures+=1
                print("ERROR",rep,policy,repr(e),flush=True)
    print("BENCHMARK COMPLETE integrity_failures="+str(failures),flush=True)
    return int(bool(failures))
if __name__=="__main__":
    sys.exit(main())
