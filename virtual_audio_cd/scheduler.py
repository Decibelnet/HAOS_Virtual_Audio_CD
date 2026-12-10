"""Single physical reader, FIFO cache misses, bounded contiguous read batches."""
from collections import OrderedDict, deque
from threading import Condition, Event, Thread, local
from contextlib import contextmanager
import time
import read_diagnostics as diag

SECTOR=2352
MAX_PENDING=32
_stream=local()

@contextmanager
def stream_disconnect_check(check,identity=None):
    """Scope the connection check to this synchronous HTTP handler thread."""
    previous=getattr(_stream,"check",None)
    previous_identity=getattr(_stream,"identity",None)
    _stream.identity=identity
    _stream.check=check
    try:
        yield
    finally:
        _stream.check=previous
        _stream.identity=previous_identity


class ScheduledReader:
    def __init__(self,reader,tracks,capacity_bytes,metrics=None,batch=128,early=False,max_pending=MAX_PENDING,interrupt_read_ahead=False,adaptive=False):
        self.reader=reader
        self.tracks=tracks
        self.capacity=capacity_bytes//SECTOR
        self.batch=min(batch,self.capacity//2)
        self.early=early
        self.interrupt_read_ahead=interrupt_read_ahead
        self.adaptive=adaptive
        self.last_track=None
        self.last_pos=None
        self.contention=0
        self.priority_credit=0
        self.priority_owner=None
        self.active=False
        self.current=None
        if max_pending<1:
            raise ValueError("max_pending must be positive")
        self.max_pending=max_pending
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
        check=getattr(_stream,"check",None)
        if check is not None and check():
            diag.observe("stream_cancel_before_queue",units=count)
            raise ConnectionResetError("Client socket disconnected")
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
                if diag.enabled:
                    diag.observe("cache_hit",units=count)
                return data
            if len(self.pending)>=self.max_pending:
                raise OSError("Scheduler request queue full")
            req={"pos":pos,"count":count,"end":end,"done":Event(),"queued":time.monotonic(),"disconnect":check if self.adaptive else None,"identity":getattr(_stream,"identity",None)}
            self.pending.append(req)
            if diag.enabled:
                diag.observe("cache_miss",units=count)
                diag.observe("queue_depth",len(self.pending))
            self.cv.notify()
        if check is None:
            req["done"].wait()
        else:
            while not req["done"].wait(.1):
                if not check():
                    continue
                with self.cv:
                    # Only remove queued work. A native read or its forward
                    # window already owned by the worker remains untouched.
                    if req in self.pending:
                        self.pending.remove(req)
                        req["error"]=ConnectionResetError("Client socket disconnected")
                        req["done"].set()
                        diag.observe("stream_cancel_pending",units=count)
                        self.cv.notify_all()
                # An active request still completes normally in the worker;
                # its disconnected HTTP handler need not wait for it.
                if not req["done"].is_set():
                    diag.observe("stream_cancel_active_wait",units=count)
                raise ConnectionResetError("Client socket disconnected")
        if diag.enabled:
            diag.observe("request_wait",time.monotonic()-req["queued"])
            diag.report()
        if "error" in req:
            raise OSError("Scheduled CD read failed") from req["error"]
        return req["data"]

    def priority(self, req):
        identity=req.get("identity")
        if identity is None:
            return None
        registry,token=identity
        return registry.scheduling_state(token,time.monotonic())

    def dispatch(self):
        # Only reorder within the oldest request's active client/track group.
        # Registry never calls the scheduler; lock order is scheduler -> registry.
        oldest=self.pending[0]
        state=self.priority(oldest) if self.adaptive else None
        if state is None:
            return self.pending.popleft(),None
        group,preferred,reserve=state
        owner=(oldest["identity"][0],preferred)
        if self.priority_owner!=owner:
            self.priority_owner=owner
            self.priority_credit=0
        p=next((q for q in self.pending if q.get("identity")==owner),None)
        b=next((q for q in self.pending if q.get("identity")!=owner),None)
        b_state=self.priority(b) if b is not None else None
        if p is None or b is None or b_state is None or b_state[0]!=group or p["end"]!=b["end"] or abs(p["pos"]-b["pos"])<=512:
            req=self.pending.popleft()
        else:
            quota,age=(16,20.) if reserve<8 else (8,15.) if reserve<15 else (4,10.)
            req=b if self.priority_credit>=quota or time.monotonic()-b["queued"]>=age else p
            self.pending.remove(req)
            diag.observe("playback_priority_dispatch",units=int(req is p))
        if not all(i in self.cache for i in range(req["pos"],req["pos"]+req["count"])):
            self.priority_credit=min(16,self.priority_credit+1) if req.get("identity")==owner else 0
        return req,self.priority(req)

    def priority_deadline(self, req, other):
        state=self.priority(req)
        if state is not None and req["identity"][1]==state[1] and other.get("identity")!=req["identity"]:
            other_state=self.priority(other)
            if other_state is not None and other_state[0]==state[0] and req["end"]==other["end"] and abs(req["pos"]-other["pos"])>512:
                return 20. if state[2]<8 else 15. if state[2]<15 else 10.
        return 5. if other["end"]==req["end"] else 3.

    def run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.pending)
                if self.closed:
                    return
                req,priority=self.dispatch()
                self.active=True
                self.current=req
                window=self.batch
                if self.adaptive:
                    track=req["end"]
                    distant=self.last_pos is not None and abs(req["pos"]-self.last_pos)>512
                    if self.last_track is not None and (track!=self.last_track or distant):
                        self.contention=min(4,self.contention+1)
                    else:
                        self.contention=max(0,self.contention-1)
                    self.last_track=track
                    self.last_pos=req["pos"]
                    if self.contention>=2:
                        window=max(self.batch,min(512,self.capacity//2))
                        diag.observe("adaptive_window",units=window)
                    if (priority is not None and req["identity"][1]==priority[1] and priority[2]<15
                            and any(q.get("identity")!=req["identity"] and q["end"]==req["end"] and (other_state:=self.priority(q)) is not None and other_state[0]==priority[0] for q in self.pending)
                            and not all(i in self.cache for i in range(req["pos"],req["pos"]+req["count"]))):
                        minimum=max(self.batch,min(768,self.capacity//2))
                        if window<minimum:
                            window=minimum
                            diag.observe("reserve_window",units=window)
            try:
                if diag.enabled:
                    diag.observe("queue_wait",time.monotonic()-req["queued"])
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
                    end=min(req["end"],pos+window)
                    cursor=pos
                    while cursor<end:
                        with self.cv:
                            if self.closed:
                                raise OSError("Scheduler closed")
                            if self.early and cursor>=pos+count and not req["done"].is_set():
                                data=self.cached(pos,count)
                                if data is None:
                                    raise OSError("Missing scheduled data")
                                req["data"]=data
                                req["done"].set()
                            # Only yield after copying every demanded byte.
                            # A nearby pending request can benefit from continued
                            # sequential fill; yield if the next FIFO request is
                            # already cached or starts outside this forward window.
                            if self.interrupt_read_ahead and self.early and req["done"].is_set() and self.pending:
                                next_req=self.pending[0]
                                next_pos=next_req["pos"]
                                next_end=next_pos+next_req["count"]
                                already_cached=all(i in self.cache for i in range(next_pos,next_end))
                                if already_cached or not (cursor<=next_pos and next_end<=end):
                                    if diag.enabled:
                                        diag.observe("read_ahead_yield",units=end-cursor)
                                    break
                            # Only abandon speculative work after demanded bytes
                            # are copied. Probe failures are not cancellation.
                            if self.adaptive and req["done"].is_set():
                                probe=req["disconnect"]
                                disconnected=False
                                if probe is not None:
                                    try:
                                        disconnected=probe()
                                    except (OSError,ValueError):
                                        pass
                                if disconnected:
                                    self.contention=0
                                    self.last_track=None
                                    self.last_pos=None
                                    diag.observe("adaptive_cancel_yield",units=end-cursor)
                                    break
                                if (window>self.batch and cursor>=pos+self.batch
                                        and self.pending
                                        and time.monotonic()-self.pending[0]["queued"]>=
                                        self.priority_deadline(req,self.pending[0])):
                                    diag.observe("adaptive_deadline_yield",units=end-cursor)
                                    break
                            if cursor in self.cache:
                                self.cache.move_to_end(cursor)
                                cursor+=1
                                continue
                            # In verified mode do not include speculative
                            # sectors in the final demanded physical read.
                            limit=pos+count if self.interrupt_read_ahead and self.early and cursor<pos+count else end
                            k=1
                            while k<8 and cursor+k<limit and cursor+k not in self.cache:
                                k+=1
                        begun=time.monotonic() if diag.enabled else None
                        raw=self.reader.sectors(cursor,k)
                        if begun is not None:
                            diag.observe("backend_read",time.monotonic()-begun,k)
                        if len(raw)!=k*SECTOR:
                            raise OSError("Short backend read")
                        with self.cv:
                            if self.closed:
                                raise OSError("Scheduler closed")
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
                with self.cv:
                    if not req["done"].is_set():
                        req["data"]=data
                        req["done"].set()
            except Exception as exc:
                with self.cv:
                    if not req["done"].is_set():
                        req["error"]=exc
                        req["done"].set()
                    elif not self.closed:
                        print(f"Scheduler forward fill stopped: {exc}",flush=True)
            finally:
                with self.cv:
                    self.active=False
                    self.current=None
                    self.cv.notify_all()

    def wait_idle(self,timeout=90):
        with self.cv:
            return self.cv.wait_for(lambda:not self.active and not self.pending,timeout)

    def close(self):
        with self.cv:
            self.closed=True
            if self.current is not None and not self.current["done"].is_set():
                self.current["error"]=OSError("Scheduler closed")
                self.current["done"].set()
            while self.pending:
                req=self.pending.popleft()
                req["error"]=OSError("Scheduler closed")
                req["done"].set()
            self.cv.notify_all()
        # Never destroy a native drive handle while its worker is reading.
        self.worker.join()
        with self.cv:
            self.cache.clear()
