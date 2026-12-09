"""Deterministic offline scheduling model; no hardware or production changes.

Two adjacent track transfers independently issue HTTP-sized PCM requests.
Model cache misses, early completion, non-interruptible forward windows,
bounded LRU and seek costs. This is not a replay of actual HTTP timings.
"""
import argparse
from collections import OrderedDict
from dataclasses import dataclass

@dataclass
class Stream:
    pos: int
    end: int
    ready: float = 0
    delivered: int = 0
    max_wait: float = 0
    first: float | None = None

def simulate(batch=128, prefer=False, seek=1.23, rate=260,
             max_wait=3.0, capacity=28532, switch=False):
    # Physical track lengths derived from the supplied Leonard Cohen TOC.
    start, boundary, end = 172712, 205480, 241790
    streams=[Stream(start,boundary),Stream(boundary,end,60)]
    if switch:
        streams[0].end=start+4500
        streams[1].ready=20
    cache=OrderedDict()
    now=0.
    head=None
    seeks=reads=0
    seek_time=0.
    peak=0
    while any(s.pos<s.end for s in streams):
        live=[s for s in streams if s.pos<s.end]
        now=max(now,min(s.ready for s in live))
        # Serve fully cached requests independently of optical scheduling.
        while True:
            hits=[s for s in live if s.pos<s.end and s.ready<=now
                  and all(i in cache for i in range(s.pos,min(s.end,s.pos+28)))]
            if not hits:
                break
            for s in hits:
                k=min(28,s.end-s.pos)
                assert all(cache[i]==i for i in range(s.pos,s.pos+k))
                for i in range(s.pos,s.pos+k):
                    cache.move_to_end(i)
                s.max_wait=max(s.max_wait,now-s.ready)
                if s.first is None: s.first=now-s.ready
                s.pos+=k
                s.delivered+=k
                s.ready=now+.002
        eligible=[s for s in live if s.pos<s.end and s.ready<=now]
        if not eligible:
            continue
        oldest=min(eligible,key=lambda s:s.ready)
        s=oldest
        if prefer and now-oldest.ready<max_wait:
            local=[x for x in eligible if head is not None and
                   x.pos<=head<min(x.end,x.pos+batch) and
                   all(i in cache for i in range(x.pos,head))]
            if local:
                s=min(local,key=lambda x:x.ready)
        begin=s.pos
        stop=min(s.end,begin+batch)
        demand=min(s.end,begin+28)
        queued=s.ready
        completed=False
        for i in range(begin,stop):
            if i not in cache:
                if head!=i:
                    seeks+=1
                    seek_time+=seek
                    now+=seek
                now+=1/rate
                reads+=1
                head=i+1
                cache[i]=i
            cache.move_to_end(i)
            while len(cache)>capacity:
                cache.popitem(last=False)
            peak=max(peak,len(cache))
            if i+1==demand:
                assert all(cache[j]==j for j in range(begin,demand))
                s.max_wait=max(s.max_wait,now-queued)
                if s.first is None: s.first=now-queued
                s.pos=demand
                s.delivered+=demand-begin
                s.ready=now+.002
                completed=True
        assert completed
    expected=sum(s.end-a for s,a in zip(streams,(start,boundary)))
    assert sum(s.delivered for s in streams)==expected
    return dict(seeks=seeks,seek_seconds=round(seek_time,3),
                elapsed=round(now,3),physical_sectors=reads,
                throughput=round(reads/now,2),peak_cache=peak,
                first=[round(s.first,3) for s in streams],
                max_wait=[round(s.max_wait,3) for s in streams])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seek",type=float,default=1.23)
    p.add_argument("--rate",type=float,default=260)
    a=p.parse_args()
    if a.seek<0 or a.rate<=0: p.error("invalid cost")
    for switch in (False,True):
        for batch,prefer in ((128,False),(512,False),(1024,False),
                             (128,True),(512,True),(1024,True)):
            print("MODEL", "short_overlap" if switch else "long_overlap",
                  "batch",batch,"locality",prefer,
                  simulate(batch,prefer,a.seek,a.rate,switch=switch))
    print("MODEL COMPLETE — synthetic sector identities checked; not PCM or hardware validation")

if __name__=="__main__":
    main()
