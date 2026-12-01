"""Controlled concurrent HTTP benchmark, no audio files."""
import hashlib
import http.client
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

SECTOR=2352

class Metrics:
    def __init__(self):
        self.lock=threading.Lock()
        self.values=defaultdict(list)
    def add(self,name,seconds):
        with self.lock:
            self.values[name].append(seconds)
    def report(self):
        with self.lock:
            for name,values in sorted(self.values.items()):
                v=sorted(values)
                print(f"{name}: count={len(v)}, total={sum(v):.3f}s, p95={v[int(.95*(len(v)-1))]:.3f}s, max={v[-1]:.3f}s")

class TimedLock:
    def __init__(self,lock,metrics):
        self.lock,self.metrics=lock,metrics
    def __enter__(self):
        t=time.monotonic()
        self.lock.acquire()
        self.metrics.add("cache lock wait",time.monotonic()-t)
        return self
    def __exit__(self,*args):
        self.lock.release()

class TimedReader:
    def __init__(self,reader,metrics):
        self.reader,self.metrics=reader,metrics
        self.next=None
    def sectors(self,pos,count):
        label="backend contiguous" if pos==self.next else "backend noncontiguous"
        t=time.monotonic()
        try:
            data=self.reader.sectors(pos,count)
            self.next=pos+count
            return data
        finally:
            self.metrics.add(label,time.monotonic()-t)

def run(device,capacity,mode,Drive,Balanced,CachedReader,ReadAhead,VirtualWav,scheduler="legacy"):
    from webdav import make_server
    drive=Drive(device)
    try:
        tracks=drive.tracks
        if len(tracks)<2:
            raise ValueError("Need two audio tracks")
        a,b=tracks[:2]
        # Two 30-second windows, with a separate short probe at track 1 start.
        ranges=[("current",a,max(a[1],a[2]-2250),a[2]),
                ("next",b,b[1],min(b[2],b[1]+2250)),
                ("probe",a,a[1],min(a[2],a[1]+150))]
        refs={}
        for label,track,start,end in ranges:
            h=hashlib.sha256()
            for pos in range(start,end,75):
                h.update(drive.sectors(pos,min(75,end-pos)))
            refs[label]=h.hexdigest()
    finally:
        drive.close()
    for concurrent in (False,True):
        print(f"Benchmark phase: {'concurrent' if concurrent else 'serial'}; mode={mode}")
        reader=Drive(device) if mode=="fast" else Balanced(device,tracks[0][1])
        metrics=Metrics()
        print(f"Scheduler: {scheduler}")
        if scheduler in ("batched","adaptive"):
            from scheduler import ScheduledReader
            ahead=cache=ScheduledReader(TimedReader(reader,metrics),tracks,capacity,metrics,
                                        batch=512 if scheduler=="adaptive" and mode=="balanced" else 128,
                                        early=scheduler=="adaptive")
        else:
            cache=CachedReader(TimedReader(reader,metrics),capacity)
            cache.lock=TimedLock(cache.lock,metrics)
            ahead=ReadAhead(cache,tracks)
        server=None
        worker=None
        try:
            files={f"/cd/Track {n:02d}.wav":VirtualWav(ahead,s,e) for n,s,e in tracks[:2]}
            server=make_server(files,port=0,host="127.0.0.1",metrics=metrics)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            def fetch(spec):
                label,(n,s,e),start,end=spec
                path=quote(f"/cd/Track {n:02d}.wav",safe="/")
                lo=44+(start-s)*SECTOR
                hi=44+(end-s)*SECTOR-1
                total=hi-lo+1
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=90)
                t=time.monotonic()
                h=hashlib.sha256()
                gaps=[]
                try:
                    conn.request("GET",path,headers={"Range":f"bytes={lo}-{hi}"})
                    response=conn.getresponse()
                    if response.status!=206 or int(response.getheader("Content-Length","0"))!=total or response.getheader("Content-Range")!=f"bytes {lo}-{hi}/{44+(e-s)*SECTOR}":
                        raise OSError("Incorrect range response")
                    remaining=total
                    while remaining:
                        before=time.monotonic()
                        data=response.read(min(65536,remaining))
                        gaps.append(time.monotonic()-before)
                        if not data:
                            raise OSError("Truncated response")
                        remaining-=len(data)
                        h.update(data)
                    elapsed=time.monotonic()-t
                    ok=h.hexdigest()==refs[label]
                    print(f"{label}: bytes={total}, elapsed={elapsed:.3f}s, rate={total/176400/elapsed:.2f}x, max client read wait={max(gaps):.3f}s, PCM={'PASS' if ok else 'MISMATCH'}")
                    return ok
                finally:
                    conn.close()
            if concurrent:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    first=pool.submit(fetch,ranges[0])
                    time.sleep(0.5)
                    second=pool.submit(fetch,ranges[1])
                    third=pool.submit(fetch,ranges[2])
                    outcomes=[x.result() for x in (first,second,third)]
            else:
                outcomes=[fetch(x) for x in ranges]
            if not ahead.wait_idle():
                raise RuntimeError("Reader did not become idle")
            metrics.report()
            print(f"Cache: hits={cache.hits}, misses={cache.misses}, evictions={cache.evictions}, peak_bytes={cache.peak*SECTOR}")
            print(f"Phase PCM integrity: {'PASS' if all(outcomes) else 'MISMATCH'}")
        finally:
            if server is not None:
                if worker is not None and worker.is_alive():
                    server.shutdown()
                    worker.join()
                server.server_close()
            ahead.close()
            reader.close()
    print("Concurrent diagnostic complete. No audio saved. Disable concurrent_test and restart to resume service.")
