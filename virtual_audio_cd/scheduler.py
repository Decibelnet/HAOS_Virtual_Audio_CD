"""Single physical reader, FIFO cache misses, bounded contiguous read batches."""
from collections import OrderedDict, deque
from threading import Condition, Event, Thread
import time

SECTOR=2352

class ScheduledReader:
    def __init__(self,reader,tracks,capacity_bytes,metrics=None):
        self.reader=reader
        self.tracks=tracks
        self.capacity=capacity_bytes//SECTOR
        self.batch=min(128,self.capacity//2)
        if self.batch<32:
            raise ValueError("Cache too small")
        self.metrics=metrics
        self.cv=Condition()
        self.cache=OrderedDict()
        self.pending=deque()
        self.closed=False
        self.hits=self.misses=self.evictions=self.peak=0
        self.worker=Thread(target=self.run,name="cd-scheduler",daemon=True)
        self.worker.start()

    def cached(self,pos,count):
        if not all(i in self.cache for i in range(pos,pos+count)):
            return None
        out=bytearray()
        for i in range(pos,pos+count):
            out.extend(self.cache[i])
            self.cache.move_to_end(i)
        return bytes(out)

    def sectors(self,pos,count):
        if count==0:
            return b""
        end=next((e for _,s,e in self.tracks if s<=pos<e),None)
        if end is None or count<0 or pos+count>end:
            raise ValueError("Invalid audio sector range")
        if count>self.batch:
            return b"".join(self.sectors(i,min(self.batch,pos+count-i))
                            for i in range(pos,pos+count,self.batch))
        with self.cv:
            if self.closed:
                raise OSError("Scheduler closed")
            data=self.cached(pos,count)
            if data is not None:
                self.hits+=count
                return data
            req={"pos":pos,"count":count,"end":end,"done":Event(),"queued":time.monotonic()}
            self.pending.append(req)
            self.cv.notify()
        req["done"].wait()
        if "error" in req:
            raise OSError("Scheduled CD read failed") from req["error"]
        return req["data"]

    def run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.pending)
                if self.closed:
                    return
                req=self.pending.popleft()
            try:
                if self.metrics:
                    self.metrics.add("scheduler queue wait",time.monotonic()-req["queued"])
                pos,count=req["pos"],req["count"]
                with self.cv:
                    data=self.cached(pos,count)
                    if data is not None:
                        self.hits+=count
                if data is None:
                    # Fill a forward window, reading only missing sectors.
                    # Cache lock is never held during optical I/O.
                    end=min(req["end"],pos+self.batch)
                    cursor=pos
                    while cursor<end:
                        with self.cv:
                            if cursor in self.cache:
                                self.cache.move_to_end(cursor)
                                cursor+=1
                                continue
                            k=1
                            while k<8 and cursor+k<end and cursor+k not in self.cache:
                                k+=1
                        raw=self.reader.sectors(cursor,k)
                        if len(raw)!=k*SECTOR:
                            raise OSError("Short backend read")
                        with self.cv:
                            self.misses+=k
                            for i in range(k):
                                self.cache[cursor+i]=raw[i*SECTOR:(i+1)*SECTOR]
                                self.cache.move_to_end(cursor+i)
                            # Protect this batch until the requesting bytes are copied.
                            while len(self.cache)>self.capacity:
                                victim=next(i for i in self.cache if not pos<=i<end)
                                del self.cache[victim]
                                self.evictions+=1
                            self.peak=max(self.peak,len(self.cache))
                        cursor+=k
                    with self.cv:
                        data=self.cached(pos,count)
                        if data is None:
                            raise OSError("Missing scheduled data")
                req["data"]=data
            except Exception as exc:
                req["error"]=exc
            finally:
                req["done"].set()

    def close(self):
        with self.cv:
            self.closed=True
            while self.pending:
                req=self.pending.popleft()
                req["error"]=OSError("Scheduler closed")
                req["done"].set()
            self.cv.notify_all()
        self.worker.join()
