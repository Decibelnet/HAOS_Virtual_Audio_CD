"""Opt-in dynamic WebDAV, Fast/adaptive only."""
import os
import fcntl
import signal
import time
from threading import Event, Thread, Lock
from disc_state import CDROM_DRIVE_STATUS, CDROM_MEDIA_CHANGED, CDSL_CURRENT, STATES
from disc_session import Session
from webdav import make_server

class Catalogue:
    def __init__(self):
        self.lock=Lock()
        self.files={}
    def publish(self,files):
        with self.lock:
            self.files=files
    def snapshot(self):
        with self.lock:
            return self.files

class GuardedDrive:
    """Serialize status checks with physical reads; latch any observed change."""
    def __init__(self,drive,fd,lock):
        self.drive=drive
        self.tracks=drive.tracks
        self.fd=fd
        self.lock=lock
        self.valid=Event()
        self.valid.set()
    def check(self):
        try:
            status=fcntl.ioctl(self.fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
            changed=fcntl.ioctl(self.fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
            if status!=4 or changed!=0:
                raise OSError(f"Media unavailable or changed: {status}/{changed}")
        except OSError:
            self.valid.clear()
            raise
    def sectors(self,pos,count):
        with self.lock:
            if not self.valid.is_set():
                raise OSError("Media retired")
            try:
                self.check()
                data=self.drive.sectors(pos,count)
                self.check()
                return data
            except Exception:
                self.valid.clear()
                raise
    def close(self):
        self.valid.clear()
        self.drive.close()

class GuardedWav:
    def __init__(self,session,wav):
        self.session=session
        self.wav=wav
        self.size=wav.size
    def read_at(self,offset,count):
        self.check()
        data=self.wav.read_at(offset,count)
        self.check()
        return data
    def check(self):
        if not self.session.valid.is_set() or not self.session.drive.valid.is_set():
            raise OSError("Disc session retired")

def run(device,Drive,VirtualWav,capacity,tag_test=False):
    catalogue=Catalogue()
    stopping=Event()
    lock=Lock()
    fd=None
    session=None
    previous=None
    retry_at=0
    server=make_server(catalogue,8765)
    worker=Thread(target=server.serve_forever,daemon=True)
    signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    signal.signal(signal.SIGINT,lambda *_:stopping.set())
    def retire():
        nonlocal session
        if session is None:
            return
        s=session
        s.valid.clear()
        s.drive.valid.clear()
        catalogue.publish({})
        print(f"Withdrawn session {s.id}",flush=True)
        s.close()
        print(f"Retired session {s.id}: cache sectors={len(s.reader.cache)}, worker stopped={not s.reader.worker.is_alive()}",flush=True)
        session=None
    worker.start()
    print("Dynamic WebDAV ready: /cd/; Fast/adaptive; empty until disc detected",flush=True)
    try:
        while not stopping.is_set():
            begun=time.monotonic()
            try:
                if fd is None:
                    fd=os.open(device,os.O_RDONLY|os.O_NONBLOCK)
                with lock:
                    status=fcntl.ioctl(fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
                    changed=fcntl.ioctl(fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
                    if session is not None and (status!=4 or changed!=0):
                        session.drive.valid.clear()
                        session.valid.clear()
                if status!=previous or changed:
                    print(f"Media state: {STATES.get(status,status)}, changed={changed}",flush=True)
                    retry_at=0
                previous=status
                if session is not None and not session.drive.valid.is_set():
                    retire()
                if status==4 and changed in (0,1) and session is None and time.monotonic()>=retry_at:
                    drive=None
                    try:
                        drive=Drive(device)
                        guarded=GuardedDrive(drive,fd,lock)
                        guarded.check()
                        session=Session(guarded,capacity)
                        drive=None
                        files={f"/cd/{session.id}/Track {n:02d}.wav":GuardedWav(session,VirtualWav(session,s,e)) for n,s,e in guarded.tracks}
                        if tag_test:
                            from wav_metadata import test_files
                            files={path:GuardedWav(session,wav) for path,wav in test_files(session,VirtualWav).items()}
                        catalogue.publish(files)
                        print(f"Published session {session.id}: {len(files)} tracks",flush=True)
                    except Exception as exc:
                        if drive is not None:
                            drive.close()
                        retire()
                        print(f"Session creation deferred: {exc}",flush=True)
                        retry_at=time.monotonic()+5
            except OSError as exc:
                print(f"Media poll failed: {exc}",flush=True)
                retire()
                if fd is not None:
                    os.close(fd)
                    fd=None
                previous=None
            stopping.wait(max(0,2-(time.monotonic()-begun)))
    finally:
        retire()
        server.shutdown()
        worker.join()
        server.server_close()
        if fd is not None:
            os.close(fd)
        print("Dynamic WebDAV stopped",flush=True)
