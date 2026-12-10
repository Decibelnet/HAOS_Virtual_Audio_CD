"""Opt-in dynamic WebDAV, Fast/adaptive only."""
import os
import fcntl
import signal
import time
import typing  # Complete stdlib typing initialization before worker threads.
from queue import Queue, Empty
from threading import Event, Thread, Lock
from disc_state import CDROM_DRIVE_STATUS, CDROM_MEDIA_CHANGED, CDSL_CURRENT, STATES
from disc_session import Session
from webdav import make_server
from metadata_recovery import Recovery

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
        self.content_type=getattr(wav,"content_type","audio/wav")
    def read_at(self,offset,count):
        self.check()
        data=self.wav.read_at(offset,count)
        self.check()
        return data
    def check(self):
        if not self.session.valid.is_set() or not self.session.drive.valid.is_set():
            raise OSError("Disc session retired")

class VirtualImage:
    """Immutable image bytes served through the same session guard as audio."""
    def __init__(self,kind,data):
        self.content_type=kind
        self.data=data
        self.size=len(data)
    def read_at(self,offset,count):
        if offset<0 or count<0:
            raise ValueError("Negative range")
        return self.data[offset:offset+count]

def prepare_verified_session(session, reading_mode, stopping):
    """Warm the first scheduler window before publishing verified audio.

    The scheduler remains the only owner of physical audio reads. The first
    verified read retains its normal accurate seek; no preroll bytes are
    assumed to have a particular sector address.
    """
    if reading_mode == "fast":
        return
    if stopping.is_set() or not session.valid.is_set():
        raise OSError("Disc preparation cancelled")
    _, start, end = session.drive.tracks[0]
    count = min(512, session.reader.capacity, end-start)
    begun = time.monotonic()
    print(f"Preparing verified audio: session={session.id}; sectors={count}", flush=True)
    session.sectors(start, count)
    with session.drive.lock:
        session.drive.check()
        if stopping.is_set() or not session.valid.is_set():
            raise OSError("Disc preparation cancelled")
    elapsed = time.monotonic()-begun
    import read_diagnostics as diag
    diag.observe("verified_prepare", elapsed, count)
    diag.report(force=True)
    print(f"Verified audio prepared: session={session.id}; sectors={count}; elapsed={elapsed:.3f}s", flush=True)


def run(device,Drive,VirtualWav,capacity,tag_test=False,auto_metadata=False,auto_artwork=False,protocol="webdav",sonic_username="",sonic_password="",configured_device=None,mqtt_companion=False,non_audio_error=(),fallback_artwork=False,reading_mode="fast",preferred_country="none",prefer_standalone=True,playback_priority=False):
    from companion import Companion,metadata_status
    companion=Companion(mqtt_companion)
    catalogue=Catalogue()
    sonic=None
    if protocol=="opensubsonic":
        from opensubsonic import SonicCatalogue,server as sonic_server
        sonic=SonicCatalogue()
    stopping=Event()
    lock=Lock()
    fd=None
    session=None
    previous=None
    unavailable_logged=False
    retry_at=0
    non_audio=False
    results=Queue()
    pending=None
    lookup_worker=None
    lookup_cancel=None
    pending_meta=None
    recovery=None
    background=False
    def lookup(sid,disc_id,physical,cancel,deadline,background=False):
        from metadata_cache import resolve,load
        try:
            meta,reason=resolve(
                disc_id,physical,cancel,
                deadline-5 if auto_artwork else deadline,
                need_release=auto_artwork,
                attempts=1 if background else 3,
                preferred_country=preferred_country,
                prefer_standalone=prefer_standalone)
        except Exception as exc:
            meta,reason=load(disc_id,physical,preferred_country,prefer_standalone),f"{type(exc).__name__}: {exc}"
        if cancel.is_set() or time.monotonic()>=deadline:
            return
        results.put((sid,meta,reason,None,False if auto_artwork and meta else True))
        if auto_artwork and meta:
            artwork=None
            try:
                from artwork import front
                artwork=front(meta,cancel,deadline)
            except Exception as exc:
                print(f"Artwork unavailable: {exc}",flush=True)
            if not cancel.is_set() and time.monotonic()<deadline:
                results.put((sid,meta,reason,artwork,True))
    def publish_once(s,meta=None,artwork=None):
        from wav_metadata import TaggedWav,production_tags
        files={}
        if not meta and not artwork and fallback_artwork:
            from artwork import fallback_cover
            artwork=fallback_cover()
            if artwork:
                print("Using bundled generic CD artwork",flush=True)
        for n,start,end in s.drive.tracks:
            wav=VirtualWav(s,start,end)
            if meta or artwork:
                row=meta[n] if meta else dict(title=f"Track {n:02d}",artist="Unknown Artist",album="Audio CD",album_artist="Unknown Artist",date="",track=f"{n}/{len(s.drive.tracks)}",disc="1")
                wav=TaggedWav(wav,production_tags(row,artwork))
            files[f"/cd/{s.id}/Track{n:02d}.wav"]=GuardedWav(s,wav)
        if artwork:
            kind,data=artwork
            filename="folder.jpg" if kind=="image/jpeg" else "folder.png"
            path=f"/cd/{s.id}/{filename}"
            files[path]=GuardedWav(s,VirtualImage(kind,data))
            print(f"Published virtual artwork: {path}; {kind}; {len(data)} bytes",flush=True)
        if sonic is not None:
            sonic.publish(s,meta,artwork,files)
        catalogue.publish(files)
        if artwork:
            print(f"Embedded front cover: {len(artwork[1])} bytes per WAV header",flush=True)
        first=next(iter(meta.values())) if meta else {}
        companion.update(catalogue_ready="ON",album_id=s.id+"-album" if sonic is not None else None,
                         album=first.get("album") or ("Audio CD" if sonic is not None else None),
                         artist=first.get("album_artist") or ("Unknown Artist" if sonic is not None else None),
                         artwork_available="ON" if artwork else "OFF",
                         metadata_source="musicbrainz" if meta else "generic")
        print(f"Published session {s.id}: {len(s.drive.tracks)} tracks; metadata={'MusicBrainz' if meta else 'generic'}",flush=True)
    def publish(s,meta=None,artwork=None):
        prepare_verified_session(s, reading_mode, stopping)
        # Metadata is optional: bad tags or cover art must not disable audio.
        from metadata_cache import validate_metadata
        if meta is not None:
            try:
                validate_metadata(meta,s.drive.tracks)
            except (ValueError,TypeError,KeyError,AttributeError):
                print("Invalid publication metadata; using generic tracks",flush=True)
                companion.update(musicbrainz_status="error")
                meta=artwork=None
        if artwork:
            from artwork import mime
            try:
                if not isinstance(artwork[1],bytes) or mime(artwork[1])!=artwork[0]:
                    raise ValueError("Invalid artwork")
            except (ValueError,TypeError,IndexError):
                artwork=None
        try:
            publish_once(s,meta,artwork)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
            if not meta and not artwork:
                raise
            print(f"Optional metadata publication failed: {type(exc).__name__}; using generic tracks",flush=True)
            companion.update(musicbrainz_status="error")
            publish_once(s)
    def recover_metadata(s,meta,artwork):
        # Never rebuild a WAV header or change an existing byte range.
        # Only the OpenSubsonic catalogue and cover resource are replaced.
        from metadata_cache import validate_metadata
        from artwork import mime
        try:
            validate_metadata(meta,s.drive.tracks)
            if artwork and (not isinstance(artwork[1],bytes) or mime(artwork[1])!=artwork[0]):
                artwork=None
            files={path:resource for path,resource in catalogue.snapshot().items()
                   if path.endswith(".wav")}
            if artwork:
                kind,data=artwork
                ext="jpg" if kind=="image/jpeg" else "png"
                files[f"/cd/{s.id}/folder.{ext}"]=GuardedWav(s,VirtualImage(kind,data))
            if not s.valid.is_set() or not s.drive.valid.is_set():
                return False
            sonic.publish(s,meta,artwork,files,refresh=True)
            catalogue.publish(files)
            first=next(iter(meta.values()))
            companion.update(album_id=s.id+"-r1-album",album=first["album"],artist=first["album_artist"],
                             artwork_available="ON" if artwork else "OFF",
                             metadata_source="musicbrainz",musicbrainz_status="retrieved")
            print(f"Live metadata recovered: {s.id}; audio resources unchanged",flush=True)
            return True
        except (ValueError,TypeError,KeyError,AttributeError,IndexError,OverflowError) as exc:
            print(f"Live metadata update rejected: {type(exc).__name__}",flush=True)
            companion.update(musicbrainz_status="error")
            return False
    def schedule_recovery(reason):
        if recovery is not None:
            from metadata_cache import not_before
            recovery.failed(reason,time.monotonic(),not_before)
            if recovery.due is not None:
                print(f"Background MusicBrainz retry scheduled in {max(0,recovery.due-time.monotonic()):.1f}s",flush=True)
    server=sonic_server(sonic,sonic_username,sonic_password) if sonic is not None else make_server(catalogue,8765)
    worker=Thread(target=server.serve_forever,daemon=True)
    signal.signal(signal.SIGTERM,lambda *_:stopping.set())
    signal.signal(signal.SIGINT,lambda *_:stopping.set())
    def retire():
        nonlocal session,pending,pending_meta,recovery,background
        recovery=None
        background=False
        pending=None
        pending_meta=None
        companion.clear()
        if lookup_cancel is not None:
            lookup_cancel.set()
        if session is None:
            return
        s=session
        s.valid.clear()
        s.drive.valid.clear()
        catalogue.publish({})
        if sonic is not None:
            sonic.clear()
        print(f"Withdrawn session {s.id}",flush=True)
        s.close()
        print(f"Retired session {s.id}: cache sectors={len(s.reader.cache)}, worker stopped={not s.reader.worker.is_alive()}",flush=True)
        session=None
    worker.start()
    print(f"Dynamic {protocol} ready: port=8765; {reading_mode}/adaptive; empty until disc detected",flush=True)
    try:
        while not stopping.is_set():
            begun=time.monotonic()
            try:
                if fd is None:
                    from drive_discovery import select
                    device=select(configured_device,quiet=True)
                    if device is None:
                        companion.update(drive_state="disconnected",drive_connected="OFF",disc_present=None)
                        if not unavailable_logged:
                            print("Waiting for accessible optical drive; catalogue empty",flush=True)
                            unavailable_logged=True
                        stopping.wait(2)
                        continue
                    fd=os.open(device,os.O_RDONLY|os.O_NONBLOCK)
                    unavailable_logged=False
                    print(f"Optical drive connected: {device}",flush=True)
                # Detect removal or a re-enumerated node even if an old fd survives.
                if os.stat(device).st_rdev!=os.fstat(fd).st_rdev:
                    raise OSError("Optical device changed; reopening")
                with lock:
                    status=fcntl.ioctl(fd,CDROM_DRIVE_STATUS,CDSL_CURRENT)
                    changed=fcntl.ioctl(fd,CDROM_MEDIA_CHANGED,CDSL_CURRENT)
                    if session is not None and (status!=4 or changed!=0):
                        session.drive.valid.clear()
                        session.valid.clear()
                if status!=previous or changed:
                    print(f"Media state: {STATES.get(status,status)}, changed={changed}",flush=True)
                    retry_at=0
                    non_audio=False
                    if session is None:
                        companion.update(audio_cd_present=None if status==4 else "OFF")
                previous=status
                companion.update(drive_connected="ON",drive_state=STATES.get(status,"NO_INFO").lower(),
                                 disc_present="ON" if status==4 else "OFF" if status in (1,2) else None)
                if session is not None and not session.drive.valid.is_set():
                    retire()
                    # A failed read without a media change must not cause a tight
                    # reopen/republish loop (and repeated jukebox triggers).
                    if status==4 and not changed:
                        retry_at=time.monotonic()+5
                while True:
                    try:
                        sid,meta,reason,artwork,complete=results.get_nowait()
                    except Empty:
                        break
                    if session is not None and pending and sid==session.id and session.drive.valid.is_set():
                        print(f"Metadata {sid}: {reason}",flush=True)
                        pending_meta=meta
                        companion.update(musicbrainz_status=metadata_status(meta,reason))
                        if complete:
                            if background:
                                if meta:
                                    recover_metadata(session,meta,artwork)
                                else:
                                    schedule_recovery(reason)
                            else:
                                publish(session,meta,artwork)
                                if not meta:
                                    schedule_recovery(reason)
                            pending=None
                            pending_meta=None
                            background=False
                if session is not None and pending and time.monotonic()>=pending:
                    if lookup_cancel is not None:
                        lookup_cancel.set()
                    print("Metadata/artwork deadline; publishing available metadata",flush=True)
                    if pending_meta is None:
                        companion.update(musicbrainz_status="timeout")
                    if background:
                        if pending_meta:
                            recover_metadata(session,pending_meta,None)
                        else:
                            schedule_recovery("lookup deadline")
                    else:
                        publish(session,pending_meta)
                        if pending_meta is None:
                            schedule_recovery("lookup deadline")
                    pending=None
                    pending_meta=None
                    background=False
                if (session is not None and recovery is not None and pending is None
                        and recovery.ready(time.monotonic())
                        and (lookup_worker is None or not lookup_worker.is_alive())
                        and results.empty()):
                    recovery.started()
                    background=True
                    companion.update(musicbrainz_status="searching")
                    pending=time.monotonic()+(15 if auto_artwork else 10)
                    lookup_cancel=Event()
                    lookup_worker=Thread(target=lookup,args=(session.id,recovery.disc_id,recovery.physical,
                                                              lookup_cancel,pending,True),daemon=True)
                    lookup_worker.start()
                    print(f"Background MusicBrainz attempt: {session.id}",flush=True)
                if status==4 and changed in (0,1) and session is None and not non_audio and time.monotonic()>=retry_at:
                    drive=None
                    try:
                        drive=Drive(device)
                        guarded=GuardedDrive(drive,fd,lock)
                        guarded.check()
                        session=Session(guarded,capacity,adaptive=reading_mode in ("balanced","secure"))
                        session.cancel_disconnected_streams=reading_mode in ("balanced","secure")
                        session.playback_priority=playback_priority and protocol=="opensubsonic" and reading_mode in ("balanced","secure")
                        print(f"Playback-aware scheduling: {session.playback_priority}",flush=True)
                        drive=None  # ownership transferred to Session
                        companion.update(audio_cd_present="ON",track_count=len(guarded.tracks),
                                         disc_duration=round(sum(e-s for _,s,e in guarded.tracks)/75,2),
                                         musicbrainz_status="searching" if auto_metadata and not tag_test else "disabled")
                        files={f"/cd/{session.id}/Track {n:02d}.wav":GuardedWav(session,VirtualWav(session,s,e)) for n,s,e in guarded.tracks}
                        if tag_test:
                            from wav_metadata import test_files
                            files={path:GuardedWav(session,wav) for path,wav in test_files(session,VirtualWav).items()}
                        if auto_metadata and not tag_test:
                            from metadata_diagnostic import identify
                            try:
                                with lock:
                                    guarded.check()
                                    disc_id,first,last,leadout,offsets=identify(device,full=True)
                                    guarded.check()
                                physical=list(guarded.tracks)
                                expected=[(n,offsets[n-first]-150,(offsets[n-first+1] if n<last else leadout)-150) for n in range(first,last+1)]
                                if expected!=physical:
                                    raise ValueError("Physical TOC differs from libdiscid TOC")
                                if sonic is not None:
                                    recovery=Recovery(disc_id,physical)
                                if lookup_worker is not None and lookup_worker.is_alive():
                                    print("Previous metadata lookup still active; using generic tracks",flush=True)
                                    companion.update(musicbrainz_status="busy")
                                    publish(session)
                                    schedule_recovery("lookup deadline")
                                else:
                                    pending=time.monotonic()+(23 if auto_artwork else 18)
                                    lookup_cancel=Event()
                                    lookup_worker=Thread(target=lookup,args=(session.id,disc_id,physical,lookup_cancel,pending),daemon=True)
                                    lookup_worker.start()
                                    print(f"Metadata lookup started: {session.id}",flush=True)
                            except Exception as exc:
                                if not guarded.valid.is_set():
                                    raise
                                print(f"Metadata identification unavailable: {exc}",flush=True)
                                companion.update(musicbrainz_status="error")
                                publish(session)
                        elif not tag_test:
                            publish(session)
                        else:
                            catalogue.publish(files)
                            companion.update(catalogue_ready="ON",metadata_source="generic")
                            print(f"Published session {session.id}: {len(files)} tracks",flush=True)
                    except non_audio_error:
                        # Drive constructor closes its own handle on rejection.
                        if drive is not None:
                            drive.close()
                        retire()
                        non_audio=True
                        companion.update(audio_cd_present="OFF")
                        print("Non-audio disc detected; waiting for media change",flush=True)
                    except Exception as exc:
                        if drive is not None:
                            drive.close()
                        retire()
                        companion.update(audio_cd_present=None)
                        print(f"Session creation deferred: {exc}",flush=True)
                        retry_at=time.monotonic()+5
            except OSError as exc:
                print(f"Media poll failed: {exc}",flush=True)
                retire()
                companion.update(drive_state="disconnected" if not os.path.exists(device or "") else "error",drive_connected="OFF",disc_present=None)
                if fd is not None:
                    os.close(fd)
                    fd=None
                previous=None
                non_audio=False
                device=None
            stopping.wait(max(0,2-(time.monotonic()-begun)))
    finally:
        retire()
        companion.close()
        server.shutdown()
        worker.join()
        server.server_close()
        if fd is not None:
            os.close(fd)
        print(f"Dynamic {protocol} stopped",flush=True)
