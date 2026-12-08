"""Experimental native cache-model sweep; not a correction-quality certification. Exclusive drive access; no audio files."""
import argparse
import collections
import ctypes as C
import ctypes.util
import hashlib
import os
import sys
import threading
import time
sys.path.insert(0,"/app")
from app import Drive, SECTOR

def bind(lib,name,result,*args):
    f=getattr(lib,name)
    f.restype=result
    f.argtypes=args
    return f

def library(name):
    path=ctypes.util.find_library(name)
    if not path:
        raise RuntimeError(f"Missing native library: {name}")
    print(f"LIBRARY {name}={path}",flush=True)
    return C.CDLL(path)

class Native:
    def __init__(self,device,mode,cache):
        cdda=library("cdio_cdda")
        para=library("cdio_paranoia")
        p=C.c_void_p
        self.cbtype=C.CFUNCTYPE(None,C.c_long,C.c_int)
        identify=bind(cdda,"cdio_cddap_identify",p,C.c_char_p,C.c_int,C.POINTER(C.c_char_p))
        open_drive=bind(cdda,"cdio_cddap_open",C.c_int,p)
        self.close_drive=bind(cdda,"cdio_cddap_close",C.c_int,p)
        init=bind(para,"cdio_paranoia_init",p,p)
        self.free=bind(para,"cdio_paranoia_free",None,p)
        modeset=bind(para,"cdio_paranoia_modeset",None,p,C.c_int)
        cachemodel=bind(para,"cdio_paranoia_cachemodel_size",C.c_int,p,C.c_int)
        self.seek_fn=bind(para,"cdio_paranoia_seek",C.c_int32,p,C.c_int32,C.c_int)
        self.read_fn=bind(para,"cdio_paranoia_read",p,p,self.cbtype)
        version=bind(para,"cdio_paranoia_version",C.c_char_p)
        first=bind(cdda,"cdio_cddap_disc_firstsector",C.c_int32,p)
        last=bind(cdda,"cdio_cddap_disc_lastsector",C.c_int32,p)
        self.events=collections.Counter()
        self.cb=self.cbtype(lambda pos,kind:self.events.update([kind]))
        self.drive=self.paranoia=None
        t=time.monotonic()
        try:
            self.drive=identify(device.encode(),0,None)
            if not self.drive:
                raise OSError("identify failed")
            identified=time.monotonic()
            rc=open_drive(self.drive)
            if rc:
                raise OSError(f"open failed: {rc}")
            opened=time.monotonic()
            self.first,self.last=first(self.drive),last(self.drive)
            self.paranoia=init(self.drive)
            if not self.paranoia:
                raise OSError("paranoia init failed")
            modeset(self.paranoia,mode)
            default=cachemodel(self.paranoia,-1)
            if cache != -1:
                cachemodel(self.paranoia,cache)
            actual=cachemodel(self.paranoia,-1)
            if actual<=0 or (cache!=-1 and actual!=cache):
                raise OSError(f"Unexpected cache model {actual}")
            self.cache=actual
            print(f"CACHE_MODEL default={default} requested={cache} actual={actual}",flush=True)
            print(f"NATIVE version={version()!r} mode={mode} first={self.first} last={self.last} identify={identified-t:.3f}s open={opened-identified:.3f}s init={time.monotonic()-opened:.3f}s",flush=True)
        except BaseException:
            self.close()
            raise
    def seek(self,pos):
        if not self.first<=pos<=self.last:
            raise ValueError("seek outside audio extent")
        result=self.seek_fn(self.paranoia,pos,os.SEEK_SET)
        if result<0:
            raise OSError(f"seek failed: {result}")
        # Native seek return semantics may report previous position.
        return result
    def read(self):
        ptr=self.read_fn(self.paranoia,self.cb)
        if not ptr:
            raise OSError("paranoia read returned NULL")
        return C.string_at(ptr,SECTOR)
    def close(self):
        if self.paranoia:
            self.free(self.paranoia)
            self.paranoia=None
        if self.drive:
            self.close_drive(self.drive)
            self.drive=None

def run(device,modes,repeats,caches):
    if sys.byteorder!="little":
        raise RuntimeError("This benchmark expects little-endian native PCM")
    d=Drive(device)
    try:
        tracks=list(d.tracks)
        if len(tracks)<9 or any(a[2]!=b[1] or a[0]+1!=b[0] for a,b in zip(tracks,tracks[1:])):
            raise ValueError("Need at least nine contiguous audio tracks")
        origin=tracks[0][1]
        # Read long sequential window to expose periodic native stalls;
        # then test track jumps and backward/interior seeks.
        windows=[("startup",origin,3000),("track5",tracks[4][1],1500),
                 ("track9",tracks[8][1],1500),("interior",tracks[8][1]+150,750),
                 ("backward",origin,750)]
        refs={}
        for name,pos,count in windows:
            if not any(s<=pos and pos+count<=e for n,s,e in tracks):
                raise ValueError(f"Window outside track: {name}")
            key=(pos,count)
            if key not in refs:
                data=d.sectors(pos,count)
                if data!=d.sectors(pos,count):
                    raise OSError(f"Unstable reference {name}")
                refs[key]=data
            print(f"REFERENCE {name} lsn={pos} sectors={count} sha256={hashlib.sha256(refs[key]).hexdigest()}",flush=True)
    finally:
        d.close()
    failures=0
    for trial in range(repeats):
        configs=[(mode,cache) for mode in modes for cache in caches]
        order=configs if trial%2==0 else list(reversed(configs))
        for mode,cache in order:
            reader=None
            def watchdog():
                print(f"WATCHDOG trial={trial+1} mode={mode} cache={cache}",flush=True)
                os._exit(124)
            timer=threading.Timer(240,watchdog)
            timer.daemon=True
            timer.start()
            try:
                started=time.monotonic()
                reader=Native(device,mode,cache)
                init=time.monotonic()-started
                # Native disc extent may include first-track pregap. Keep
                # all requested positions in the validated libcdio audio TOC.
                if reader.first>origin or reader.last<tracks[-1][2]-1:
                    raise OSError("Native readable extent does not contain validated audio TOC")
                print(f"EXTENT native={reader.first}..{reader.last} validated={origin}..{tracks[-1][2]-1}; explicit absolute LSN seeks; PCM verification required",flush=True)
                print(f"METHOD trial={trial+1} mode={mode} cache={reader.cache} init_total={init:.3f}s",flush=True)
                for name,pos,count in windows:
                    reader.events.clear()
                    t=time.monotonic()
                    rc=reader.seek(pos)
                    seek=time.monotonic()-t
                    data=bytearray()
                    durations=[]
                    for i in range(count):
                        before=time.monotonic()
                        data.extend(reader.read())
                        durations.append(time.monotonic()-before)
                        if i==0:
                            first=time.monotonic()-t
                        if durations[-1]>=.5:
                            print(f"STALL mode={mode} cache={cache} window={name} lsn={pos+i} read={durations[-1]:.3f}s",flush=True)
                    total=time.monotonic()-t
                    match=bytes(data)==refs[(pos,count)]
                    events=dict(sorted(reader.events.items()))
                    # SKIP=6, READERR=12, CACHEERR=13. Corrected transport
                    # errors are recorded separately from PCM equality.
                    if not match or any(events.get(k,0) for k in (6,12,13)):
                        failures+=1
                    print(f"RESULT trial={trial+1} mode={mode} cache={cache} window={name} lsn={pos} sectors={count} seek_rc={rc} seek={seek:.3f}s first={first:.3f}s total={total:.3f}s max_read={max(durations):.3f}s sequential_sectors_per_s={(count-1)/max(sum(durations[1:]),1e-9):.1f} match={match} callbacks={events} sha256={hashlib.sha256(data).hexdigest()}",flush=True)
            except Exception as exc:
                failures+=1
                print(f"ERROR trial={trial+1} mode={mode} cache={cache}: {exc}",flush=True)
            finally:
                if reader:
                    reader.close()
                timer.cancel()
    print(f"BENCHMARK COMPLETE failures={failures}",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--device",default="/dev/sr0")
    parser.add_argument("--modes",type=int,nargs="+",choices=(6,255),default=[6,255])
    parser.add_argument("--repeats",type=int,choices=range(1,5),default=2)
    parser.add_argument("--caches",type=int,nargs="+",choices=(-1,1200,900,600,300),default=[-1,900,600,300])
    args=parser.parse_args()
    run(args.device,args.modes,args.repeats,args.caches)
