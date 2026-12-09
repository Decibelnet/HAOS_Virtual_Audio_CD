"""Physical switching benchmark, using installed dev.7 code, no changes to /app.
Two legitimate readers establish contention; a socketpair confirms cancellation
of track 7 during an active forward read. Track 8 continues; track 2 is uncached.
Socketpair tests the production poll predicate, not the entire HTTP stack.
"""
import argparse, hashlib, inspect, os, socket, sys, threading, time
sys.path.insert(0,"/app")
import scheduler
import read_diagnostics as diag
from app import Drive, VerifiedDrive, Balanced, SECTOR
from webdav import disconnected_socket

def candidate(cancel=False):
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
    if cancel:
        replace('"queued":time.monotonic()}','"queued":time.monotonic(),"disconnect":check}')
        replace("                            if cursor in self.cache:",
                '''                            if (req["done"].is_set() and req["disconnect"] is not None
                                    and req["disconnect"]()):
                                self.cancel_yields+=1
                                self.abandoned+=end-cursor
                                self.contention=0
                                self.last_track=None
                                break
                            if cursor in self.cache:''')
        replace("        self.worker=Thread(","        self.cancel_yields=0\n        self.abandoned=0\n        self.worker=Thread(")
    namespace=dict(vars(scheduler))
    exec(compile(source,"<experimental scheduler>","exec"),namespace)
    return namespace["ScheduledReader"]


class ObservedDrive:
    def __init__(self,drive,policy,trigger,release):
        self.drive=drive
        self.policy=policy
        self.trigger=trigger
        self.release=release
        self.reader=None
        self.event=None
        self.calls=0
    def sectors(self,pos,count):
        self.calls+=1
        r=self.reader
        # Gate BEFORE a native read in an already active speculative window.
        # Same relative offset for all policies; FIFO cannot expand.
        with r.cv:
            req=r.current
            eligible=(req is not None and req["end"]==self.drive.tracks[6][2]
                      and req["done"].is_set() and pos>=req["pos"]+48
                      and any(q["end"]==self.drive.tracks[7][2] for q in r.pending)
                      and (self.policy=="fifo" or r.contention>=2))
            if eligible and not self.trigger.is_set():
                self.event=(req["pos"],pos,count,len(r.pending))
                self.trigger.set()
                gated=True
            else:
                gated=False
        if gated and not self.release.wait(10):
            raise RuntimeError("Switch coordination timeout")
        return self.drive.sectors(pos,count)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device",default="/dev/sr0")
    p.add_argument("--modes",nargs="+",choices=("balanced","secure"),default=["balanced","secure"])
    p.add_argument("--repeats",type=int,choices=(1,2,3),default=2)
    p.add_argument("--policies",nargs="+",choices=("fifo","adaptive","cancel_reset"),default=["fifo","adaptive","cancel_reset"])
    a=p.parse_args()
    classes={"fifo":scheduler.ScheduledReader,"adaptive":candidate(),"cancel_reset":candidate(True)}
    d=Drive(a.device)
    refs={}
    lengths={2:750,7:3000,8:3000}
    try:
        tracks=list(d.tracks)
        assert [t[0] for t in tracks[:8]]==list(range(1,9))
        selected={n:next(t for t in tracks if t[0]==n) for n in lengths}
        for n,(tn,s,e) in selected.items():
            k=lengths[n]
            if s+k>e: raise ValueError("Track too short")
            data=d.sectors(s,k)
            if len(data)!=k*SECTOR or data!=d.sectors(s,k): raise OSError("Unstable reference")
            refs[n]=data
            print(f"REFERENCE track={n} lsn={s} sectors={k} sha256={hashlib.sha256(data).hexdigest()}",flush=True)
    finally:
        d.close()
    failures=0
    for rep in range(a.repeats):
        configs=[(m,k) for m in a.modes for k in a.policies]
        if rep%2: configs.reverse()
        for mode,policy in configs:
            reader=drive=None
            threads=[]
            trigger=threading.Event()
            release=threading.Event()
            gate=threading.Event()
            abort=threading.Event()
            errors=[]
            results={}
            optical=[]
            server,peer=socket.socketpair()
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
                drive=VerifiedDrive(a.device,mode,300)
                if list(drive.tracks)!=tracks: raise OSError("TOC changed")
                observed=ObservedDrive(drive,policy,trigger,release)
                reader=classes[policy](observed,tracks,64*1024*1024,early=True)
                observed.reader=reader
                reader.sectors(tracks[0][1],128)
                if not reader.wait_idle(60): raise OSError("Warmup timeout")
                def stream(n):
                    s=selected[n][1]
                    delivered=0
                    first=None
                    waits=[]
                    cancelled=False
                    try:
                        if n==8 and not gate.wait(30): raise OSError("Overlap timeout")
                        check=(lambda:disconnected_socket(server)) if n==7 else None
                        with scheduler.stream_disconnect_check(check):
                            for offset in range(0,lengths[n],28):
                                if abort.is_set(): raise OSError("Peer failed")
                                k=min(28,lengths[n]-offset)
                                q=time.monotonic()
                                raw=reader.sectors(s+offset,k)
                                wait=time.monotonic()-q
                                if raw!=refs[n][offset*SECTOR:(offset+k)*SECTOR]:
                                    raise AssertionError("PCM mismatch")
                                delivered+=k
                                waits.append(wait)
                                if first is None: first=wait
                                if n==7 and delivered>=336: gate.set()
                    except ConnectionResetError:
                        if n!=7 or not disconnected_socket(server):
                            errors.append("Unexpected disconnect")
                        else: cancelled=True
                    except BaseException as exc:
                        errors.append(repr(exc))
                        abort.set()
                        gate.set()
                    finally:
                        results[n]=(delivered,first,max(waits,default=0),cancelled)
                for n in (7,8):
                    t=threading.Thread(target=stream,args=(n,),daemon=True)
                    threads.append(t);t.start()
                if not trigger.wait(90): raise OSError("No qualifying active forward window")
                if not reader.active: raise OSError("No active read")
                with reader.cv:
                    if any(i in reader.cache for i in range(selected[2][1],selected[2][1]+28)):
                        raise OSError("Track 2 unexpectedly cached")
                # Full disconnect, not a legal write-half-close.
                peer.close()
                if not disconnected_socket(server): raise OSError("Disconnect not confirmed")
                begun=time.monotonic()
                t=threading.Thread(target=stream,args=(2,),daemon=True)
                threads.append(t);t.start()
                # Ensure the new miss is queued before releasing the gated native read.
                limit=time.monotonic()+2
                while time.monotonic()<limit:
                    with reader.cv:
                        queued=any(q["pos"]==selected[2][1] for q in reader.pending)
                    if queued: break
                    time.sleep(.001)
                if not queued: raise OSError("New track did not queue")
                release.set()
                for t in threads:t.join(120)
                if any(t.is_alive() for t in threads): raise OSError("Stream timeout")
                if errors: raise OSError(str(errors))
                if not reader.wait_idle(60): raise OSError("Drain timeout")
                for n,v in sorted(results.items()):
                    print(f"STREAM track={n} delivered={v[0]} first={v[1]} max_wait={v[2]:.3f}s cancelled={v[3]} pcm_match=True",flush=True)
                stats=diag.snapshot()[0]
                cy=getattr(reader,"cancel_yields",0)
                ok=(results[7][3] and results[7][0]>0 and results[8][0]==lengths[8]
                    and results[2][0]==lengths[2] and not optical and reader.peak<=reader.capacity
                    and (policy!="cancel_reset" or cy>0))
                print(f"RESULT trial={rep+1} mode={mode} policy={policy} pass={ok} trigger={observed.event} switch_first={results[2][1]:.3f}s cancel_yields={cy} abandoned_sectors={getattr(reader,'abandoned',0)} expanded={getattr(reader,'expanded',0)} seeks={stats.get('gst_seek_to_sample',(0,))[0]} optical_errors={len(optical)}",flush=True)
                failures+=not ok
            except Exception as exc:
                failures+=1
                print(f"ERROR trial={rep+1} mode={mode} policy={policy}: {exc}",flush=True)
            finally:
                abort.set();gate.set();release.set()
                if reader is not None:reader.close()
                for t in threads:t.join(5)
                if drive is not None:drive.close()
                server.close();peer.close()
                Balanced.report_error=staticmethod(original)
                timer.cancel()
    print(f"BENCHMARK COMPLETE failures={failures}",flush=True)
    return int(bool(failures))

if __name__=="__main__":
    sys.exit(main())
