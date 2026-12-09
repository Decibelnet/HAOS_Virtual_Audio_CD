"""Physical overlap benchmark using the installed dev.7 scheduler and backend.

Experimental scheduler is compiled in memory; no installed files are changed.
VACD must be stopped. Tests two independently progressing track windows.
This benchmark does not exercise HTTP cancellation or measure player underruns.
"""
import argparse
import hashlib
import inspect
import os
import sys
import threading
import time

sys.path.insert(0,"/app")
import scheduler
import read_diagnostics as diag
from app import Drive, VerifiedDrive, Balanced, SECTOR

def candidate():
    source=inspect.getsource(scheduler.ScheduledReader)
    def replace(old,new):
        nonlocal source
        if source.count(old)!=1:
            raise RuntimeError("Unexpected installed scheduler source: "+old)
        source=source.replace(old,new)
    replace("        self.worker=Thread(",
            "        self.last_track=None\n        self.contention=0\n        self.expanded=0\n        self.deadline_yields=0\n        self.worker=Thread(")
    replace('                self.current=req',
            '''                self.current=req
                track=req["end"]
                if self.last_track is not None and track!=self.last_track:
                    self.contention=min(4,self.contention+1)
                else:
                    self.contention=max(0,self.contention-1)
                self.last_track=track
                window=self.batch
                if self.contention>=2:
                    window=min(512,self.capacity//2)
                    self.expanded+=1''')
    replace('end=min(req["end"],pos+self.batch)',
            'end=min(req["end"],pos+window)')
    replace('                            if cursor in self.cache:',
            '''                            # Do not cut the original base window or
                            # abandon requested bytes. Reserve time for a
                            # competing seek; this is not a hard deadline.
                            if (window>self.batch and cursor>=pos+self.batch
                                    and req["done"].is_set() and self.pending
                                    and time.monotonic()-self.pending[0]["queued"]>=3.0):
                                self.deadline_yields+=1
                                break
                            if cursor in self.cache:''')
    namespace=dict(vars(scheduler))
    exec(compile(source,"<experimental scheduler>","exec"),namespace)
    return namespace["ScheduledReader"]

def digest(data):
    return hashlib.sha256(data).hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device",default="/dev/sr0")
    p.add_argument("--modes",nargs="+",choices=("balanced","secure"),default=["balanced","secure"])
    p.add_argument("--sectors",type=int,default=3000)
    p.add_argument("--repeats",type=int,choices=(1,2,3),default=1)
    a=p.parse_args()
    if a.sectors<1000 or a.sectors>12000:
        p.error("sectors must be 1000..12000")
    experiment=candidate()
    d=Drive(a.device)
    refs={}
    try:
        tracks=list(d.tracks)
        selected=[next(t for t in tracks if t[0]==n) for n in (7,8)]
        if selected[0][2]!=selected[1][1]:
            raise ValueError("Tracks 7 and 8 must be contiguous")
        for n,s,e in selected:
            if s+a.sectors>e: raise ValueError("Track too short")
            data=d.sectors(s,a.sectors)
            if len(data)!=a.sectors*SECTOR or data!=d.sectors(s,a.sectors):
                raise OSError("Unstable direct reference")
            refs[n]=digest(data)
            print(f"REFERENCE track={n} lsn={s} sectors={a.sectors} sha256={refs[n]}",flush=True)
    finally:
        d.close()
    failures=0
    for rep in range(a.repeats):
        configs=[(m,k) for m in a.modes for k in ("fifo","adaptive")]
        if rep%2: configs.reverse()
        for mode,policy in configs:
            drive=None
            reader=None
            workers=[]
            gate=threading.Event()
            abort=threading.Event()
            errors=[]
            results={}
            optical=[]
            original=Balanced.report_error
            def report(src,sector,kind):
                optical.append((kind,sector))
                original(src,sector,kind)
            Balanced.report_error=staticmethod(report)
            timer=threading.Timer(600,lambda: (print("WATCHDOG",flush=True),os._exit(124)))
            timer.daemon=True
            timer.start()
            try:
                diag.configure(True)
                drive=VerifiedDrive(a.device,mode,300)
                if list(drive.tracks)!=tracks: raise OSError("TOC changed")
                cls=experiment if policy=="adaptive" else scheduler.ScheduledReader
                reader=cls(drive,tracks,64*1024*1024,early=True)
                reader.sectors(tracks[0][1],128)
                if not reader.wait_idle(60): raise OSError("Warmup timeout")
                before=diag.snapshot()[0]
                base_reads=reader.misses
                started=time.monotonic()
                def stream(n,s,e):
                    try:
                        if n==8 and not gate.wait(60): raise OSError("Overlap gate timeout")
                        t=time.monotonic()
                        h=hashlib.sha256()
                        waits=[]
                        first=None
                        for pos in range(s,s+a.sectors,28):
                            if abort.is_set(): raise OSError("Peer failed")
                            k=min(28,s+a.sectors-pos)
                            q=time.monotonic()
                            raw=reader.sectors(pos,k)
                            wait=time.monotonic()-q
                            waits.append(wait)
                            if first is None: first=wait
                            if len(raw)!=k*SECTOR: raise OSError("Short PCM")
                            h.update(raw)
                            if n==7 and pos+k-s>=336: gate.set()
                        match=h.hexdigest()==refs[n]
                        results[n]=(match,first,max(waits),time.monotonic()-t,h.hexdigest())
                    except BaseException as exc:
                        errors.append(repr(exc))
                        abort.set()
                        gate.set()
                workers=[threading.Thread(target=stream,args=t,daemon=True) for t in selected]
                for w in workers: w.start()
                for w in workers: w.join(500)
                if any(w.is_alive() for w in workers): raise OSError("Worker timeout")
                if errors: raise OSError(str(errors))
                if not reader.wait_idle(60): raise OSError("Scheduler drain timeout")
                elapsed=time.monotonic()-started
                after=diag.snapshot()[0]
                def delta(key,index):
                    return after.get(key,(0,0,0,0))[index]-before.get(key,(0,0,0,0))[index]
                seeks=delta("gst_seek_to_sample",0)
                seek_time=delta("gst_seek_to_sample",1)
                for n,(match,first,wait,duration,sha) in sorted(results.items()):
                    print(f"STREAM track={n} match={match} first={first:.3f}s max_wait={wait:.3f}s elapsed={duration:.3f}s sha256={sha}",flush=True)
                ok=(len(results)==2 and all(x[0] for x in results.values())
                    and not optical and reader.peak<=reader.capacity)
                print(f"RESULT trial={rep+1} mode={mode} policy={policy} pass={ok} seeks={seeks} seek_time={seek_time:.3f}s elapsed={elapsed:.3f}s delivered_sectors_per_s={2*a.sectors/elapsed:.2f} physical_sectors={reader.misses-base_reads} expanded={getattr(reader,'expanded',0)} deadline_yields={getattr(reader,'deadline_yields',0)} peak_cache={reader.peak} optical_errors={len(optical)}",flush=True)
                failures+=not ok
            except Exception as exc:
                failures+=1
                print(f"ERROR mode={mode} policy={policy}: {exc}",flush=True)
            finally:
                abort.set()
                gate.set()
                if reader is not None: reader.close()
                for w in workers: w.join(5)
                if drive is not None: drive.close()
                Balanced.report_error=staticmethod(original)
                timer.cancel()
    print(f"BENCHMARK COMPLETE failures={failures}",flush=True)
    return int(bool(failures))

if __name__=="__main__":
    sys.exit(main())
