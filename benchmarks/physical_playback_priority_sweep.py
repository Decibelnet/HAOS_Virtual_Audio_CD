"""Physical dev.9 playback-priority comparison; no installed files modified.
Stop VACD first. Uses explicit synthetic stream roles, not HTTP inference.
"""
import argparse, hashlib, inspect, json, os, sys, threading, time
sys.path.insert(0,"/app")
import scheduler
import read_diagnostics as diag
from app import Drive, VerifiedDrive, Balanced, SECTOR

def candidate(ratio):
    src=inspect.getsource(scheduler.ScheduledReader)
    changes=[
        ('        self.worker=Thread(', '        self.credit=0\n        self.priority_dispatches=0\n        self.worker=Thread('),
        ('"disconnect":check if self.adaptive else None}', '"disconnect":check if self.adaptive else None,"role":threading.current_thread().name}'),
        ('                req=self.pending.popleft()\n                self.active=True', '''                p=next((q for q in self.pending if q["role"]=="playback"),None)
                b=next((q for q in self.pending if q["role"]=="background"),None)
                if p is not None and b is not None and p["end"]==b["end"] and abs(p["pos"]-b["pos"])>512:
                    req=b if self.credit>=2 or time.monotonic()-b["queued"]>=10 else p
                    self.pending.remove(req)
                    self.priority_dispatches+=1
                else:
                    req=self.pending.popleft()
                if not all(i in self.cache for i in range(req["pos"],req["pos"]+req["count"])):
                    self.credit=0 if req["role"]=="background" else min(2,self.credit+1)
                self.active=True'''),
        ('(5.0 if self.pending[0]["end"]==req["end"] else 3.0)', '''(10.0 if req["role"]=="playback" and self.pending[0]["role"]=="background" and self.pending[0]["end"]==req["end"] and abs(self.pending[0]["pos"]-req["pos"])>512 else
                                         5.0 if self.pending[0]["end"]==req["end"] else 3.0)''')]
    for old,new in changes:
        if src.count(old)!=1: raise RuntimeError("Expected exact dev.9 scheduler anchor: "+old)
        src=src.replace(old,new)
    src=src.replace('self.credit>=2','self.credit>='+str(ratio)).replace('min(2,self.credit+1)','min('+str(ratio)+',self.credit+1)')
    ns=dict(vars(scheduler),threading=threading)
    exec(compile(src,"<priority candidate>","exec"),ns)
    return ns["ScheduledReader"]

def trial(device,tracks,refs,starts,limits,policy,seconds,rep,experiment):
    drive=reader=None
    workers=[]
    stop=threading.Event()
    cv=threading.Condition()
    stats={k:0 for k in starts}
    waits={k:[] for k in starts}
    hashes={k:hashlib.sha256() for k in starts}
    consumed=0.
    missing=0.
    samples=[]
    underrun_ticks=0
    underrun_events=0
    was_missing=False
    next_sample=0.
    errors=[]
    optical=[]
    original=Balanced.report_error
    def report(src,sector,kind):
        optical.append((kind,sector))
        original(src,sector,kind)
    Balanced.report_error=staticmethod(report)
    timer=threading.Timer(300,lambda:(print("WATCHDOG",flush=True),os._exit(124)))
    timer.daemon=True
    timer.start()
    try:
        diag.configure(True)
        drive=VerifiedDrive(device,"balanced",300)
        if list(drive.tracks)!=tracks: raise OSError("TOC changed")
        reader=experiment(drive,tracks,64*1024*1024,early=True,adaptive=True)
        reader.sectors(tracks[0][1],128)
        if not reader.wait_idle(60): raise OSError("Warmup timeout")
        def producer(role):
            try:
                cap=limits[role]
                while stats[role]<cap and not stop.is_set():
                    with cv:
                        if role=="playback":
                            cv.wait_for(lambda:stop.is_set() or stats[role]-consumed<4500)
                    if stop.is_set(): break
                    n=min(28,cap-stats[role])
                    offset=stats[role]
                    t=time.monotonic()
                    raw=reader.sectors(starts[role]+offset,n)
                    elapsed=time.monotonic()-t
                    if raw!=refs[role][offset*SECTOR:(offset+n)*SECTOR]:
                        raise OSError("PCM mismatch "+role)
                    hashes[role].update(raw)
                    with cv:
                        waits[role].append(elapsed)
                        stats[role]+=n
                        cv.notify_all()
            except Exception as e:
                errors.append(repr(e))
                stop.set()
                with cv: cv.notify_all()
        bg=threading.Thread(target=producer,args=("background",),name="background",daemon=True)
        workers.append(bg)
        bg.start()
        time.sleep(8)
        with cv: bg_before=stats["background"]
        before=diag.snapshot()[0]
        start=time.monotonic()
        playback=threading.Thread(target=producer,args=("playback",),name="playback",daemon=True)
        workers.append(playback)
        playback.start()
        with cv:
            cv.wait_for(lambda:stop.is_set() or stats["playback"]>=150,15)
            ready=time.monotonic()-start
            ready_pass=stats["playback"]>=150 and ready<=15.05 and not errors
        playstart=time.monotonic()
        prev=playstart
        with cv:
            samples.append([0.0,round(stats['playback']/75,3)])
        next_sample=1.
        if ready_pass:
            while prev<playstart+seconds and not stop.is_set():
                time.sleep(.1)
                now=min(time.monotonic(),playstart+seconds)
                need=(now-prev)*75
                prev=now
                with cv:
                    take=min(need,max(0,stats["playback"]-consumed))
                    consumed+=take
                    missing+=need-take
                    starved=need-take>0.000001
                    underrun_ticks+=int(starved)
                    underrun_events+=int(starved and not was_missing)
                    was_missing=starved
                    if now-playstart>=next_sample or now>=playstart+seconds:
                        samples.append([round(now-playstart,3),round(max(0,stats['playback']-consumed)/75,3)])
                        next_sample+=1.
                    cv.notify_all()
        with cv:
            at_end=dict(stats)
            elapsed=time.monotonic()-start
            stop.set()
            cv.notify_all()
        for w in workers: w.join(30)
        if any(w.is_alive() for w in workers): raise OSError("Worker timeout")
        if errors: raise OSError(str(errors))
        if not reader.wait_idle(60): raise OSError("Scheduler drain timeout")
        after=diag.snapshot()[0]
        def delta(key,i):
            return after.get(key,(0,0,0,0))[i]-before.get(key,(0,0,0,0))[i]
        matches={k:hashes[k].digest()==hashlib.sha256(refs[k][:stats[k]*SECTOR]).digest() and stats[k]>0 for k in stats}
        integrity=all(matches.values()) and not optical and reader.peak<=reader.capacity
        result=dict(trial=rep,policy=policy,integrity=integrity,ready_s=round(ready,3),ready_pass=ready_pass,
            dropout_s=round(missing/75,3) if ready_pass else None,played_s=round(consumed/75,3),
            background_audio_s=round((at_end["background"]-bg_before)/75,3),
            playback_rate=round(at_end["playback"]/elapsed,2),
            background_max_wait_s=round(max(waits["background"],default=0),3),
            playback_max_wait_s=round(max(waits["playback"],default=0),3),
            seeks=delta("gst_seek_to_sample",0),seek_time_s=round(delta("gst_seek_to_sample",1),3),
            priority_dispatches=getattr(reader,"priority_dispatches",0),
            verified_bytes=sum(stats.values())*SECTOR,hash_matches=matches,peak_cache=reader.peak,
            optical_errors=len(optical),underrun_events=underrun_events,underrun_ticks=underrun_ticks,
            min_sampled_buffer_s=min((x[1] for x in samples),default=None),
            max_sampled_buffer_s=max((x[1] for x in samples),default=None))
        print('BUFFER '+json.dumps(dict(trial=rep,policy=policy,samples=samples)),flush=True)
        print("RESULT "+json.dumps(result,sort_keys=True),flush=True)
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
    p.add_argument("--seconds",type=int,default=90,choices=(60,90))
    p.add_argument("--repeats",type=int,default=2,choices=(1,2))
    p.add_argument('--ratios',nargs='+',type=int,choices=(2,3,4),default=[3,4])
    a=p.parse_args()
    experiments={r:candidate(r) for r in a.ratios}
    d=Drive(a.device)
    refs={}
    try:
        tracks=list(d.tracks)
        _,start,end=next(t for t in tracks if t[0]==2)
        starts={"background":start,"playback":start+23550}
        limits={"background":16000,"playback":9000}
        for k,s in starts.items():
            n=limits[k]
            if s+n>end: raise ValueError("Track 2 too short for benchmark")
            raw=d.sectors(s,n)
            if len(raw)!=n*SECTOR or raw!=d.sectors(s,n):
                raise OSError("Unstable direct reference "+k)
            refs[k]=raw
            print("REFERENCE",k,s,n,hashlib.sha256(raw).hexdigest(),flush=True)
    finally:
        d.close()
    failures=0
    for rep in range(1,a.repeats+1):
        for ratio in (a.ratios if rep==1 else list(reversed(a.ratios))):
            policy=f"{ratio}:1"
            print("BEGIN",rep,policy,flush=True)
            try:
                failures+=not trial(a.device,tracks,refs,starts,limits,policy,a.seconds,rep,experiments[ratio])
            except Exception as e:
                failures+=1
                print("ERROR",rep,policy,repr(e),flush=True)
    print("BENCHMARK COMPLETE integrity_failures="+str(failures),flush=True)
    return int(bool(failures))
if __name__=="__main__":
    sys.exit(main())
