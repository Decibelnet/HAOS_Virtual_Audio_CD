"""Physical cross-track benchmark, dev.15. Simulated MA intent and HTTP lifecycle.
A: production; B: current-item main audio; C: also initial matching probe.
"""
import argparse, hashlib, inspect, json, os, sys, threading, time
sys.path.insert(0,"/app")
import scheduler
import read_diagnostics as diag
from app import Drive, VerifiedDrive, Balanced, SECTOR
from webdav import StreamInference
from ma_observer import Observer
SID="0123456789ab"

class EarlyObserver(Observer):
    def decision(self):
        choice=super().decision()
        if choice[1]!="await_audio":
            return choice
        active=[v for v in self.queues.values() if v[3] and v[2] in ("playing","paused")]
        matches=[t for t,(i,r) in self.requests.items() if i==active[0][0] and r=="header_probe"]
        return (max(matches),"initial_matching_probe") if matches else choice

class HybridRegistry(StreamInference):
    def __init__(self,policy):
        super().__init__()
        self.observer=EarlyObserver() if policy=="C" else Observer()
        self.observer.ready=True
    def intent(self,track):
        self.observer.queue(dict(queue_id="test",active=track is not None,state="playing" if track is not None else "idle",
            current_item=dict(media_item=dict(provider="opensubsonic--test",item_id=f"{SID}-track-{track}"))))
    def begin_role(self,track,lsn,start,size,header):
        token,reason,_=self.begin(SID,lsn,"ma",start,size-1,size,header,time.monotonic(),True)
        self.observer.begin(token,f"{SID}-track-{track}",reason)
        return token,reason
    def finish(self,token):
        self.observer.finish(token)
        return super().finish(token)
    def scheduling_state(self,token,now):
        with self.observer.lock:
            preferred,_=self.observer.decision()
        with self.lock:
            entry=self.active.get(token)
            target=self.active.get(preferred)
            if not entry or not entry[1] or not target or not target[1] or preferred not in self.reserves:
                return None
            key=entry[0]
            if (key[0],key[2])!=(target[0][0],target[0][2]):
                return None
            return (key[0],key[2]),preferred,self.reserves[preferred].estimate(now)[2]

def estimated_reserve(sectors,first_delivery,now,margin=1.0):
    """Conservative clock from first delivered PCM, no consumer information."""
    if first_delivery is None:
        return 0.0
    return max(0.0,sectors/75-max(0.0,now-first_delivery)-margin)

def reserve_band(seconds):
    return 0 if seconds<8 else 1 if seconds<15 else 2

def candidate(policy):
    if policy=="A":
        return scheduler.ScheduledReader
    src=inspect.getsource(scheduler.ScheduledReader)
    for old in (' or p["end"]!=b["end"]',' and req["end"]==other["end"]',' and q["end"]==req["end"]'):
        if src.count(old)!=1: raise RuntimeError("Expected dev.15 scheduler anchor: "+old)
        src=src.replace(old,"")
    ns=dict(vars(scheduler))
    exec(compile(src,"<cross-track candidate>","exec"),ns)
    return ns["ScheduledReader"]

def preload_control():
    for policy in ("B","C"):
        reg=HybridRegistry(policy)
        reg.intent(4)
        old,_=reg.begin_role(4,85370,44,63000000,44)
        probe,_=reg.begin_role(5,112422,0,65000000,44)
        assert reg.scheduling_state(probe,time.monotonic())[1]==old
        reg.intent(5)
        state=reg.scheduling_state(probe,time.monotonic())
        assert (state is None if policy=="B" else state[1]==probe)
        main,_=reg.begin_role(5,112422,44,65000000,44)
        assert reg.scheduling_state(old,time.monotonic())[1]==main
        reg.finish(probe)
        assert reg.scheduling_state(old,time.monotonic())[1]==main
        reg.intent(None)
        assert reg.scheduling_state(main,time.monotonic()) is None
    print("PRELOAD_CONTROL PASS: synthetic registry intent and lifecycle",flush=True)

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
        registry=StreamInference() if policy=="A" else HybridRegistry(policy)
        tokens={}
        header=44
        track_info={k:next(t for t in tracks if t[1]<=starts[k]<t[2]) for k in roles}
        def prefer(role):
            if role is not None:
                n,track_start,track_end=track_info[role]
                size=header+(track_end-track_start)*SECTOR
                offset=0 if role=="probe" else header+(starts[role]-track_start)*SECTOR
                if policy!="A":
                    registry.intent(n)
                if role=="seek1":
                    temp,_,_=registry.begin(SID,track_start,"ma",0,size-1,size,header,time.monotonic(),True)
                    registry.finish(temp)
                if policy=="A":
                    token,reason,_=registry.begin(SID,track_start,"ma",offset,size-1,size,header,time.monotonic(),True)
                else:
                    token,reason=registry.begin_role(n,track_start,offset,size,header)
                if role=="seek1" and reason!="distant_same_track_seek":
                    raise RuntimeError("Failed synthetic seek inference: "+reason)
                tokens[role]=token
            elif policy!="A":
                registry.intent(None)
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
                            registry.delivered(tokens[role],header+(starts[role]-track_info[role][1]+offset)*SECTOR,n*SECTOR,time.monotonic())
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
        switch=time.monotonic()
        prefer("probe")
        probe=launch("probe")
        probe.join(15)
        probe_ready=delivered["probe"]>=limits["probe"]
        if not probe_ready:
            disconnected["probe"].set()
            probe.join(30)
        if probe.is_alive(): raise OSError("Probe did not terminate")
        probe_elapsed=time.monotonic()-switch
        prefer("seek2")
        second=launch("seek2")
        play("seek2",seconds)
        total_ready=probe_elapsed+phases[-1]["ready_s"]
        phases[-1]["probe_ready"]=probe_ready
        phases[-1]["probe_s"]=round(probe_elapsed,3)
        phases[-1]["combined_ready_s"]=round(total_ready,3)
        phases[-1]["combined_deadline_pass"]=probe_ready and phases[-1]["ready_pass"] and total_ready<=15.0
        print("SWITCH "+json.dumps(phases[-1]),flush=True)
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
            handovers=handovers,estimator=estimator_rows,preferred_cleared=not registry.preferred and (policy=="A" or registry.observer.decision()[0] is None),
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
    preload_control()
    experiments={p:candidate(p) for p in ("A","B","C")}
    d=Drive(a.device)
    refs={}
    try:
        tracks=list(d.tracks)
        _,s4,e4=next(t for t in tracks if t[0]==4)
        _,s5,e5=next(t for t in tracks if t[0]==5)
        starts={"original":s4,"seek1":s4+261*75,"probe":s5,"seek2":s5}
        limits={"original":15000,"seek1":min(10000,e4-starts["seek1"]),"probe":150,"seek2":min(15000,e5-s5)}
        if s4+limits["original"]+1024>starts["seek1"] or limits["seek1"]<4500 or limits["seek2"]<9000:
            raise ValueError("Test disc incompatible")
        for k,pos in starts.items():
            n=limits[k]
            raw=d.sectors(pos,n)
            if len(raw)!=n*SECTOR or raw!=d.sectors(pos,n): raise OSError("Unstable reference "+k)
            refs[k]=raw
            print("REFERENCE",k,pos,n,hashlib.sha256(raw).hexdigest(),flush=True)
    finally:
        d.close()
    failures=0
    for rep in range(1,a.repeats+1):
        for policy in (("A","B","C") if rep==1 else ("C","B","A")):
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
