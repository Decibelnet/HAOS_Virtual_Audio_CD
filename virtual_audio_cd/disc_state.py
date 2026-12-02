"""Read-only Linux CD-ROM state diagnostic; no streaming or audio extraction."""
import os
import fcntl
import signal
import time

CDROM_DRIVE_STATUS=0x5326
CDROM_MEDIA_CHANGED=0x5325
CDSL_CURRENT=0x7fffffff
STATES={0:"NO_INFO",1:"NO_DISC",2:"TRAY_OPEN",3:"DRIVE_NOT_READY",4:"DISC_OK"}

def run(device, Drive, interval=2):
    stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    print(f"Disc state diagnostic: {device}, interval={interval}s; no audio reads or WebDAV",flush=True)
    fd=None
    previous=None
    pending=True
    try:
        while not stopping:
            begun=time.monotonic()
            try:
                if fd is None:
                    fd=os.open(device,os.O_RDONLY|os.O_NONBLOCK)
                status=fcntl.ioctl(fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
                try:
                    changed=fcntl.ioctl(fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
                except OSError as exc:
                    changed=f"unsupported/failed errno={exc.errno}"
                label=STATES.get(status,f"UNKNOWN({status})")
                print(f"Disc poll: state={label}, media_changed={changed}, elapsed={time.monotonic()-begun:.3f}s",flush=True)
                if status!=previous or changed==1:
                    print(f"Disc event: {STATES.get(previous,previous)} -> {label}, change_flag={changed}",flush=True)
                    pending=True
                previous=status
                if status==4 and pending:
                    reader=None
                    t=time.monotonic()
                    try:
                        reader=Drive(device)
                        print(f"Audio TOC: tracks={len(reader.tracks)}, first={reader.tracks[0]}, last={reader.tracks[-1]}, elapsed={time.monotonic()-t:.3f}s",flush=True)
                        pending=False
                    except Exception as exc:
                        print(f"Audio TOC unavailable: {exc}",flush=True)
                        # Retry only on state/change event, not every idle poll.
                        pending=False
                    finally:
                        if reader is not None:
                            reader.close()
            except OSError as exc:
                print(f"Disc poll error: errno={exc.errno}, {exc}",flush=True)
                if fd is not None:
                    os.close(fd)
                    fd=None
                previous=None
                pending=True
            deadline=begun+interval
            while not stopping and time.monotonic()<deadline:
                time.sleep(min(0.2,max(0,deadline-time.monotonic())))
    finally:
        if fd is not None:
            os.close(fd)
        print("Disc state diagnostic stopped",flush=True)
