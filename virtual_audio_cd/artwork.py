"""Bounded front cover retrieval from Cover Art Archive, no audio storage."""
import os
import struct
import zlib
from metadata_diagnostic import read_bounded
import re
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT=Path("/data/cd_artwork")
LIMIT=512*1024
MAX_ENTRIES=256
def dimensions_ok(w,h):
    return 1<=w<=2048 and 1<=h<=2048 and w*h<=4_194_304

def mime(data):
    """Check container structure and dimensions, without decoding pixels."""
    if len(data)>LIMIT:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        pos=8
        ihdr=idat=False
        while pos+12<=len(data):
            n=int.from_bytes(data[pos:pos+4],"big")
            kind=data[pos+4:pos+8]
            end=pos+12+n
            if end>len(data):
                return None
            payload=data[pos+8:end-4]
            if zlib.crc32(kind+payload)!=int.from_bytes(data[end-4:end],"big"):
                return None
            if not ihdr:
                if kind!=b"IHDR" or n!=13:
                    return None
                w,h=struct.unpack(">II",payload[:8])
                if not dimensions_ok(w,h):
                    return None
                ihdr=True
            elif kind==b"IHDR":
                return None
            if kind==b"IDAT" and n:
                idat=True
            if kind==b"IEND":
                return "image/png" if n==0 and idat and end==len(data) else None
            pos=end
    elif data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        pos=2
        frame=False
        while pos+4<=len(data):
            if data[pos]!=255:
                return None
            while pos<len(data) and data[pos]==255:
                pos+=1
            if pos+3>len(data):
                return None
            marker=data[pos]
            n=int.from_bytes(data[pos+1:pos+3],"big")
            end=pos+1+n
            if n<2 or end>len(data)-2:
                return None
            payload=data[pos+3:end]
            if marker in (0xc0,0xc1,0xc2):
                if len(payload)<6:
                    return None
                h,w=struct.unpack(">HH",payload[1:5])
                if not dimensions_ok(w,h):
                    return None
                frame=True
            if marker==0xda:
                return "image/jpeg" if frame and len(payload)>=4 and end<len(data)-2 else None
            pos=end
    return None

def front(meta,cancel,deadline):
    if cancel.is_set() or time.monotonic()>=deadline:
        return None
    ids={m.get("release_id") for m in meta.values()}
    if len(ids)!=1:
        return None
    rid=ids.pop()
    if not isinstance(rid,str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",rid):
        return None
    path=ROOT/(rid+".img")
    try:
        with path.open("rb") as f:
            data=f.read(LIMIT+1)
        kind=mime(data)
        if len(data)<=LIMIT and kind:
            print(f"Artwork cache hit: {rid}; {len(data)} bytes",flush=True)
            return kind,data
    except OSError:
        pass
    remaining=deadline-time.monotonic()
    if cancel.is_set() or remaining<0.5:
        return None
    try:
        url=f"https://coverartarchive.org/release/{rid}/front-250"
        req=urllib.request.Request(url,headers={"User-Agent":"HAOS-Virtual-Audio-CD/0.2.6 (https://github.com/Decibelnet/HAOS_Virtual_Audio_CD)","Accept":"image/jpeg,image/png"})
        with urllib.request.urlopen(req,timeout=min(5,remaining)) as response:
            data=read_bounded(response,LIMIT,cancel,deadline)
        if cancel.is_set() or time.monotonic()>=deadline:
            return None
        kind=mime(data)
        if len(data)>LIMIT or not kind:
            print("Artwork rejected: unsupported image or size limit",flush=True)
            return None
        print(f"Artwork downloaded: {rid}; {kind}; {len(data)} bytes",flush=True)
        temporary=None
        try:
            ROOT.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=ROOT,prefix=".tmp-",delete=False) as f:
                temporary=f.name
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary,path)
            temporary=None
            entries=sorted(ROOT.glob("*.img"),key=lambda p:p.stat().st_mtime,reverse=True)
            for old in entries[MAX_ENTRIES:]:
                old.unlink()
        except OSError as exc:
            print(f"Artwork cache write failed: {exc}",flush=True)
        finally:
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
        return kind,data
    except urllib.error.HTTPError as exc:
        print(f"Artwork unavailable: HTTP {exc.code}",flush=True)
    except Exception as exc:
        print(f"Artwork unavailable: {exc}",flush=True)
    return None


def fallback_cover(path=None):
    """Load bundled generic cover locally; a missing or invalid file is harmless."""
    path=Path(path) if path is not None else Path(__file__).with_name("fallback.jpg")
    try:
        with path.open("rb") as f:
            data=f.read(LIMIT+1)
        if mime(data)=="image/jpeg":
            return "image/jpeg",data
    except OSError:
        pass
    print("Bundled generic artwork unavailable",flush=True)
    return None
