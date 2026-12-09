"""Experimental disc lifecycle diagnostic, isolated from WebDAV."""
import os
import fcntl
import signal
import time
import hashlib
import uuid
from threading import Event, Thread, Lock
from disc_state import CDROM_DRIVE_STATUS, CDROM_MEDIA_CHANGED, CDSL_CURRENT, STATES
from scheduler import ScheduledReader, SECTOR

class Session:
    def __init__(self,drive,capacity,interrupt_read_ahead=False,adaptive=False):
        self.drive=drive
        self.id=uuid.uuid4().hex[:12]
        self.valid=Event()
        self.valid.set()
        self.reader=ScheduledReader(drive,drive.tracks,capacity,early=True,interrupt_read_ahead=interrupt_read_ahead,adaptive=adaptive)
        self.close_lock=Lock()
        self.closed=False
    def sectors(self,pos,count):
        if not self.valid.is_set():
            raise OSError("Retired disc session")
        data=self.reader.sectors(pos,count)
        if not self.valid.is_set():
            raise OSError("Retired disc session")
        return data
    def close(self):
        self.valid.clear()
        with self.close_lock:
            if self.closed:
                return
            self.reader.close()
            self.drive.close()
            self.closed=True

def run(device,Drive,capacity):
    stopping=Event()
    signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    signal.signal(signal.SIGINT,lambda *_:stopping.set())
    fd=None
    session=None
    retired=None
    worker=None
    previous=None
    retry_at=0
    def sample(s):
        # Repeated small reads at advancing positions exercise the real scheduler.
        # No PCM is retained outside its bounded cache.
        n,start,end=s.drive.tracks[0]
        pos=start
        count=0
        try:
            while s.valid.is_set() and not stopping.is_set():
                k=min(32,end-pos)
                data=s.sectors(pos,k)
                if count==0:
                    print(f"Session {s.id}: first sample SHA256={hashlib.sha256(data).hexdigest()}",flush=True)
                count+=1
                if count%10==0:
                    print(f"Session {s.id}: sample reads={count}",flush=True)
                pos+=k
                if pos>=end:
                    pos=start
                stopping.wait(0.4)
        except Exception as exc:
            print(f"Session {s.id}: sample ended: {exc}",flush=True)
            s.valid.clear()
    def retire():
        nonlocal session,worker,retired
        if session is None:
            return
        s=session
        s.valid.clear()
        print(f"Retiring session {s.id}",flush=True)
        s.close()
        if worker is not None:
            worker.join()
            worker=None
        # Verify a stale session cannot return even previously cached bytes.
        try:
            s.sectors(s.drive.tracks[0][1],1)
        except OSError:
            print(f"Session {s.id}: stale read rejected; cache sectors={len(s.reader.cache)}; worker stopped={not s.reader.worker.is_alive()}",flush=True)
        else:
            raise RuntimeError("Retired session returned audio")
        retired=s.id
        session=None
    print("Session lifecycle diagnostic: Fast/adaptive, no WebDAV, sample reads every 0.4s",flush=True)
    try:
        while not stopping.is_set():
            begun=time.monotonic()
            try:
                if fd is None:
                    fd=os.open(device,os.O_RDONLY|os.O_NONBLOCK)
                status=fcntl.ioctl(fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
                changed=fcntl.ioctl(fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
                if changed not in (0,1):
                    raise OSError("Unexpected media-change status")
                print(f"Session poll: {STATES.get(status,status)}, changed={changed}, elapsed={time.monotonic()-begun:.3f}s",flush=True)
                if status!=previous or changed:
                    retry_at=0
                previous=status
                if session is not None and (status!=4 or changed or not session.valid.is_set()):
                    retire()
                if status==4 and session is None and time.monotonic()>=retry_at:
                    drive=None
                    try:
                        drive=Drive(device)
                        # Recheck after opening the audio handle and reading TOC.
                        ready=fcntl.ioctl(fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
                        flag=fcntl.ioctl(fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
                        if ready!=4 or flag!=0:
                            raise OSError("Media changed during session creation; retry")
                        session=Session(drive,capacity)
                        drive=None
                        print(f"Created session {session.id}: tracks={len(session.drive.tracks)}, previous={retired}, cache sectors={len(session.reader.cache)}",flush=True)
                        worker=Thread(target=sample,args=(session,),daemon=True)
                        worker.start()
                    except Exception as exc:
                        if drive is not None:
                            drive.close()
                        print(f"Session creation deferred: {exc}",flush=True)
                        retry_at=time.monotonic()+5
            except OSError as exc:
                print(f"Session poll error: {exc}",flush=True)
                retire()
                if fd is not None:
                    os.close(fd)
                    fd=None
                previous=None
            stopping.wait(max(0,2-(time.monotonic()-begun)))
    finally:
        stopping.set()
        retire()
        if fd is not None:
            os.close(fd)
        print("Session lifecycle diagnostic stopped",flush=True)
