"""Bounded front cover retrieval from Cover Art Archive, no audio storage."""
import os
import re
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT=Path("/data/cd_artwork")
LIMIT=512*1024
MAX_ENTRIES=256
def mime(data):
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB\x60\x82"):
        return "image/png"
    return None

def front(meta,cancel,deadline):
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
            data=response.read(LIMIT+1)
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
