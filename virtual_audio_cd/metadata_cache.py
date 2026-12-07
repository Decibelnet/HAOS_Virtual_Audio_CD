"""Bounded, persistent, metadata-only cache and transient retry policy."""
import json
import math
import os
import re
import time
import tempfile
import urllib.error
from pathlib import Path
from email.utils import parsedate_to_datetime
from metadata_diagnostic import lookup_exact

FIELDS={"title","artist","album","album_artist","date","track","disc"}
ROOT=Path("/data/cd_metadata")
MAX_BYTES=512*1024
MAX_ENTRIES=256
last_request=0.0
not_before=0.0

def cache_path(disc_id, preferred_country="none",
               prefer_standalone=False):
    if not re.fullmatch(r"[A-Za-z0-9._-]{28}", disc_id):
        raise ValueError("Invalid disc ID")

    if not re.fullmatch(r"none|[A-Z]{2}", preferred_country):
        raise ValueError("Invalid country preference")

    if type(prefer_standalone) is not bool:
        raise ValueError("Invalid standalone preference")

    suffix = ""
    if preferred_country != "none" or prefer_standalone:
        suffix = f"-p1-{preferred_country}-{int(prefer_standalone)}"

    return ROOT / (disc_id + suffix + ".json")

def validate_metadata(meta,physical):
    """Validate both fresh and cached tags before they reach playback."""
    if not isinstance(meta,dict) or set(meta)!={n for n,_,_ in physical}:
        raise ValueError("Metadata track set mismatch")
    for n,row in meta.items():
        if not isinstance(row,dict) or set(row) not in (FIELDS,FIELDS|{"release_id"}):
            raise ValueError("Invalid metadata fields")
        for value in row.values():
            if not isinstance(value,str) or "\0" in value or len(value.encode("utf-8"))>4096:
                raise ValueError("Invalid metadata text")
        if not row["title"].strip() or not row["album"].strip():
            raise ValueError("Missing metadata title")
        if row["track"]!=f"{n}/{len(physical)}" or not re.fullmatch(r"[0-9]{1,3}",row["disc"]) or not 1<=int(row["disc"])<=999:
            raise ValueError("Invalid track or disc number")
        rid=row.get("release_id","")
        if rid and not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",rid):
            raise ValueError("Invalid release ID")
    return meta

def load(disc_id,physical,preferred_country="none",
         prefer_standalone=False):
    try:
        path=cache_path(disc_id,preferred_country,prefer_standalone)
        with path.open("rb") as f:
            raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            raise ValueError("Cache entry too large")
        obj=json.loads(raw)
        if obj["version"]!=1 or obj["disc_id"]!=disc_id or obj["toc"]!=[list(t) for t in physical]:
            raise ValueError("Cached TOC mismatch")
        tracks=obj["tracks"]
        if set(tracks)!={str(n) for n,_,_ in physical}:
            raise ValueError("Cached tracks mismatch")
        return validate_metadata({int(n):meta for n,meta in tracks.items()},physical)
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"Metadata cache ignored: {exc}",flush=True)
        return None

def save(disc_id,physical,meta,preferred_country="none",
         prefer_standalone=False):
    temporary=None
    try:
        validate_metadata(meta,physical)
        path=cache_path(disc_id,preferred_country,prefer_standalone)
        ROOT.mkdir(parents=True,exist_ok=True)
        raw=json.dumps({"version":1,"disc_id":disc_id,"toc":physical,"tracks":meta},ensure_ascii=False).encode("utf-8")
        if len(raw)>MAX_BYTES:
            raise ValueError("Cache entry too large")
        with tempfile.NamedTemporaryFile(dir=ROOT,prefix=".tmp-",delete=False) as f:
            temporary=f.name
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary,path)
        temporary=None
        print(f"Metadata cache saved: {disc_id}",flush=True)
        entries=sorted(ROOT.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)
        for old in entries[MAX_ENTRIES:]:
            old.unlink()
    except Exception as exc:
        print(f"Metadata cache write failed: {exc}",flush=True)
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass

def retry_after(exc):
    value=exc.headers.get("Retry-After") if exc.headers else None
    if not value:
        return 0
    try:
        seconds=float(value)
        return max(0,seconds) if math.isfinite(seconds) else 0
    except ValueError:
        try:
            return max(0,parsedate_to_datetime(value).timestamp()-time.time())
        except (ValueError,TypeError,OverflowError):
            return 0

def resolve(disc_id,physical,cancel,deadline,need_release=False,
            attempts=3,preferred_country="none",prefer_standalone=False):
    global last_request,not_before
    meta=load(disc_id,physical,preferred_country,prefer_standalone)
    if meta is not None and (not need_release or all(m.get("release_id") for m in meta.values())):
        return meta,"cache hit"
    fallback=meta
    if fallback is not None:
        print("Legacy metadata cache: refreshing release ID for artwork",flush=True)
    print(f"Metadata cache miss: {disc_id}",flush=True)
    delay=0
    for attempt in range(1,attempts+1):
        wait=max(delay,last_request+1.1-time.monotonic(),not_before-time.monotonic(),0)
        if time.monotonic()+wait>=deadline or cancel.wait(wait) or cancel.is_set():
            return fallback,"legacy cache fallback" if fallback else "lookup cancelled or retry exceeds deadline"
        remaining=deadline-time.monotonic()
        if remaining<0.5:
            return fallback,"legacy cache fallback" if fallback else "lookup deadline"
        last_request=time.monotonic()
        print(f"MusicBrainz attempt {attempt}/{attempts}",flush=True)
        try:
            meta,reason=lookup_exact(
                disc_id,physical,
                timeout=min(5,remaining),
                cancel=cancel,
                deadline=deadline,
                preferred_country=preferred_country,
                prefer_standalone=prefer_standalone)
            if cancel.is_set() or time.monotonic()>=deadline:
                return fallback,"legacy cache fallback" if fallback else "lookup deadline or cancelled"
            if meta is not None:
                validate_metadata(meta,physical)
                save(disc_id,physical,meta,preferred_country,prefer_standalone)
            return (fallback,"legacy cache fallback") if meta is None and fallback else (meta,reason)
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            print(f"Invalid MusicBrainz metadata: {type(exc).__name__}",flush=True)
            return fallback,"legacy cache fallback" if fallback else "invalid metadata"
        except urllib.error.HTTPError as exc:
            if exc.code not in (429,500,502,503,504):
                if fallback is not None:
                    return fallback,"legacy cache fallback"
                raise
            delay=max(2**attempt,retry_after(exc))
            not_before=max(not_before,time.monotonic()+delay)
            print(f"Transient MusicBrainz HTTP {exc.code}; retry delay={delay:.1f}s",flush=True)
        except (urllib.error.URLError,TimeoutError,ConnectionError) as exc:
            delay=2**attempt
            not_before=max(not_before,time.monotonic()+delay)
            print(f"Transient MusicBrainz error: {exc}; retry delay={delay}s",flush=True)
    return fallback,"legacy cache fallback" if fallback else "transient retries exhausted"
