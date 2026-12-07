"""One-shot MusicBrainz exact disc-ID lookup; no audio extraction."""
import ctypes as C
import ctypes.util
import json
import time
import unicodedata
import re
import urllib.request
import urllib.error
import urllib.parse

def identify(device, full=False):
    lib=C.CDLL(ctypes.util.find_library("discid") or "libdiscid.so.0")
    def bind(name,result,*args):
        f=getattr(lib,name)
        f.restype,f.argtypes=result,args
        return f
    p=C.c_void_p
    handle=bind("discid_new",p)()
    if not handle:
        raise OSError("libdiscid allocation failed")
    try:
        read=bind("discid_read_sparse",C.c_int,p,C.c_char_p,C.c_uint)
        if not read(handle,device.encode(),0):
            msg=bind("discid_get_error_msg",C.c_char_p,p)(handle)
            raise OSError(msg.decode(errors="replace") if msg else "TOC read failed")
        disc_id=bind("discid_get_id",C.c_char_p,p)(handle).decode()
        first=bind("discid_get_first_track_num",C.c_int,p)(handle)
        last=bind("discid_get_last_track_num",C.c_int,p)(handle)
        leadout=bind("discid_get_sectors",C.c_int,p)(handle)
        offset=bind("discid_get_track_offset",C.c_int,p,C.c_int)
        offsets=[offset(handle,n) for n in range(first,last+1)]
        print(f"Disc ID: {disc_id}; first={first}; last={last}; leadout={leadout}")
        print(f"TOC offsets: {offsets}")
        return (disc_id,first,last,leadout,offsets) if full else (disc_id,last-first+1)
    finally:
        bind("discid_free",None,p)(handle)

def credit(obj):
    return "".join(x.get("name",x.get("artist",{}).get("name",""))+x.get("joinphrase","")
                   for x in obj.get("artist-credit",[])) or "[unknown]"

def run(device):
    print("MusicBrainz exact disc identification diagnostic; no WebDAV")
    try:
        disc_id,count=identify(device)
        query=urllib.parse.urlencode({"fmt":"json","inc":"recordings+artist-credits","cdstubs":"no"})
        url=f"https://musicbrainz.org/ws/2/discid/{urllib.parse.quote(disc_id,safe='')}?{query}"
        req=urllib.request.Request(url,headers={"User-Agent":"HAOS-Virtual-Audio-CD/0.2.2 (https://github.com/Decibelnet/HAOS_Virtual_Audio_CD)","Accept":"application/json"})
        print("Querying MusicBrainz for exact disc ID")
        try:
            with urllib.request.urlopen(req,timeout=20) as response:
                raw=response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:
                raise ValueError("MusicBrainz response exceeds diagnostic limit")
            result=json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code==404:
                print("NO EXACT MATCH: disc ID not associated with a release")
                return
            raise
        releases=result.get("releases",[])
        print(f"MusicBrainz releases returned: {len(releases)}")
        candidates=0
        for release in releases:
            for medium in release.get("media",[]):
                if not any(d.get("id")==disc_id for d in medium.get("discs",[])):
                    continue
                candidates+=1
                print(f"Candidate {candidates}: {release.get('title')} | {credit(release)} | date={release.get('date')} | country={release.get('country')} | release={release.get('id')} | disc={medium.get('position')}")
                tracks=medium.get("tracks",[])
                print(f"Track count: {len(tracks)} (physical={count})")
                for track in tracks:
                    rec=track.get("recording",{})
                    artist=credit(track) if track.get("artist-credit") else credit(rec)
                    print(f"  {track.get('number')}: {track.get('title',rec.get('title'))} | {artist} | length_ms={track.get('length')}")
        print(f"Exact matching media: {candidates}; no automatic selection")
        if not candidates:
            print("No verified matching medium in response; retain generic metadata")
    except Exception as exc:
        print(f"Metadata diagnostic failed: {type(exc).__name__}: {exc}")
    finally:
        print("Metadata diagnostic complete; no audio saved")

def read_bounded(response,limit,cancel=None,deadline=None):
    """Cooperative deadline/cancellation between bounded network reads."""
    data=bytearray()
    while True:
        if cancel is not None and cancel.is_set():
            raise TimeoutError("Lookup cancelled")
        if deadline is not None and time.monotonic()>=deadline:
            raise TimeoutError("Lookup deadline")
        block=response.read1(min(65536,limit+1-len(data)))
        if not block:
            return bytes(data)
        data.extend(block)
        if len(data)>limit:
            raise ValueError("Response exceeds size limit")

def lookup_exact(disc_id,physical,timeout=8,cancel=None,deadline=None,preferred_country="none",prefer_standalone=False):
    """Select equivalent exact media with verified positions and durations."""
    query=urllib.parse.urlencode({"fmt":"json","inc":"recordings+artist-credits","cdstubs":"no"})
    url=f"https://musicbrainz.org/ws/2/discid/{urllib.parse.quote(disc_id,safe='')}?{query}"
    req=urllib.request.Request(url,headers={"User-Agent":"HAOS-Virtual-Audio-CD/0.2.12 (https://github.com/Decibelnet/HAOS_Virtual_Audio_CD)","Accept":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as response:
            raw=read_bounded(response,8*1024*1024,cancel,deadline)
    except urllib.error.HTTPError as exc:
        if exc.code==404:
            return None,"no exact match"
        raise
    if len(raw)>8*1024*1024:
        raise ValueError("MusicBrainz response exceeds limit")
    return select_exact(json.loads(raw),disc_id,physical,preferred_country,prefer_standalone)

def normalized(value):
    return " ".join(unicodedata.normalize("NFC",value).casefold().split())

def candidate_metadata(release,medium,physical):
    tracks=medium.get("tracks",[])
    if len(tracks)!=len(physical):
        return None,"track count mismatch"
    result={}
    for (n,s,e),track in zip(physical,tracks):
        if track.get("position")!=n:
            return None,"track position mismatch"
        duration=track.get("length")
        if duration is not None and abs(duration-(e-s)*1000/75)>2000:
            return None,"track duration mismatch"
        rec=track.get("recording",{})
        title=track.get("title") or rec.get("title")
        if not title or not release.get("title"):
            return None,"missing title"
        result[n]={"title":title,"artist":credit(track) if track.get("artist-credit") else credit(rec),
                   "album":release["title"],"album_artist":credit(release),"date":release.get("date") or "",
                   "track":f"{n}/{len(physical)}","disc":str(medium.get("position") or 1),"release_id":release.get("id") or ""}
    return result,"verified"

def select_exact(response,disc_id,physical,preferred_country="none",prefer_standalone=False):
    """Never choose between conflicting verified audio identities."""
    matches=[]
    for release in response.get("releases",[]):
        for medium in release.get("media",[]):
            if any(d.get("id")==disc_id for d in medium.get("discs",[])):
                matches.append((release,medium))
    print(f"MusicBrainz exact matching media: {len(matches)}",flush=True)
    verified=[]
    for release,medium in matches:
        meta,reason=candidate_metadata(release,medium,physical)
        front=release.get("cover-art-archive",{}).get("front") is True
        print(f"MusicBrainz candidate: {release.get('id')}; title={release.get('title')!r}; "
              f"country={release.get('country')}; date={release.get('date')}; "
              f"disc={medium.get('position')}; front={front}; {reason}",flush=True)
        if meta is not None:
            verified.append((release,medium,meta,front))
    if not verified:
        return None,"no verified exact match" if matches else "no exact match"
    if len(verified)==1:
        return verified[0][2],"unique verified exact match"
    # Missing lengths were accepted for unique releases historically, but are
    # insufficient evidence for automatic selection among multiple candidates.
    if any(t.get("length") is None for _,m,_,_ in verified for t in m.get("tracks",[])):
        return None,"ambiguous exact matches: missing track durations"
    def identity(meta):
        return tuple(tuple(normalized(meta[n][key]) for key in
                           ("album","album_artist","title","artist"))
                     for n,_,_ in physical)
    text_agrees = len({identity(meta) for _,_,meta,_ in verified})==1
    # Recording MBIDs are stronger evidence than display text. Never ignore a
    # known recording-ID conflict, even when all display text agrees.
    def recording_ids(medium):
        ids=[]
        for track in medium.get("tracks",[]):
            rid=track.get("recording",{}).get("id")
            ids.append(rid.lower() if isinstance(rid,str) and
                       re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",rid)
                       else None)
        return ids
    sequences=[recording_ids(m) for _,m,_,_ in verified]
    conflict=False
    for i,(n,_,_) in enumerate(physical):
        ids={seq[i] for seq in sequences if seq[i] is not None}
        if len(ids)>1:
            conflict=True
            print(f"MusicBrainz recording conflict: track={n}; ids={sorted(ids)}",flush=True)
        for field in ("album","album_artist","title","artist"):
            values=sorted({meta[n][field] for _,_,meta,_ in verified})
            if len({normalized(v) for v in values})>1 and (field not in ("album","album_artist") or i==0):
                print(f"MusicBrainz metadata difference: track={n}; field={field}; values={values!r}",flush=True)
    if conflict:
        return None,"ambiguous exact matches: conflicting recording MBIDs"
    recordings_agree=all(all(seq) for seq in sequences) and all(seq==sequences[0] for seq in sequences)
    print(f"MusicBrainz equivalence: text_agrees={text_agrees}; recording_MBIDs_agree={recordings_agree}",flush=True)
    if not text_agrees and not recordings_agree:
        return None,f"ambiguous exact matches: {len(verified)} verified media disagree on audio metadata"
    selection_reason=[]
    def album_identity(candidate):
        return tuple(normalized(candidate[2][physical[0][0]][field])
                     for field in ("album","album_artist"))
    def standalone(candidate):
        release,medium,_,_=candidate
        # A complete single-medium release is evidence of standalone packaging,
        # not proof of the original pressing or of release-group type.
        media=release.get("media",[])
        return len(media)==1 and medium.get("position")==1 and release.get("media-count",1)==1
    def country_rank(candidate):
        country=candidate[0].get("country")
        order=[preferred_country]
        if preferred_country=="GB":
            order.append("XE")
        if "XW" not in order:
            order.append("XW")
        return order.index(country) if country in order else len(order)
    if recordings_agree and prefer_standalone and len({album_identity(c) for c in verified})>1:
        single=[c for c in verified if standalone(c)]
        if single and len({album_identity(c) for c in single})==1:
            verified=single
            selection_reason.append("standalone album preference")
    if preferred_country!="none" and (text_agrees or recordings_agree):
        best=min(map(country_rank,verified))
        preferred=[c for c in verified if country_rank(c)==best]
        if len(preferred)<len(verified):
            verified=preferred
            selection_reason.append("preferred country or regional fallback")
    if not text_agrees:
        # The audio can be equivalent across unrelated compilation releases.
        # Keep album identity conservative rather than assign a different album.
        albums={tuple(normalized(meta[physical[0][0]][field]) for field in ("album","album_artist"))
                for _,_,meta,_ in verified}
        if len(albums)!=1:
            return None,"ambiguous exact matches: album identity differs despite matching recordings"
    def rank(candidate):
        release,medium,meta,front=candidate
        # Prefer known front artwork, then GB, then official status.
        # Stable IDs break ties, not response ordering.
        return (not front,release.get("country")!="GB",
                release.get("status")!="Official",
                not bool(release.get("date")),
                release.get("date") or "",release.get("id") or "",
                int(medium.get("position") or 1))
    release,medium,meta,front=min(verified,key=rank)
    if selection_reason:
        print("MusicBrainz selection preference: "+ "; ".join(selection_reason),flush=True)
    print(f"MusicBrainz selected representative release: {release.get('id')}; "
          f"country={release.get('country')}; front={front}; "
          f"equivalent media={len(verified)}; physical edition not uniquely identified",flush=True)
    return meta,f"{len(verified)} equivalent verified exact matches" + (" (recording MBIDs)" if recordings_agree else " (text metadata)") + ("; "+"; ".join(selection_reason) if selection_reason else "")
