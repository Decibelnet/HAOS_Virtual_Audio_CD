"""Experimental read-only OpenSubsonic adapter for the live CD catalogue."""
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from webdav import make_server

class SonicCatalogue:
    def __init__(self):
        self.lock = Lock()
        self.state = None
        self.starred = {}

    def clear(self):
        with self.lock:
            self.state = None
            self.starred.clear()

    def snapshot(self):
        with self.lock:
            if self.state is None:
                return None
            session, album, artists, songs, resources = self.state
            def decorate(row):
                result = dict(row)
                if row["id"] in self.starred:
                    result["starred"] = self.starred[row["id"]]
                return result
            return (session, decorate(album), [decorate(a) for a in artists],
                    [decorate(s) for s in songs], resources)

    def set_starred(self, ids, value):
        """Favourites are session-local; never restore or mutate a retired disc."""
        with self.lock:
            if not value:
                for item in ids:
                    self.starred.pop(item, None)
                return True
            if self.state is None:
                return False
            session, album, artists, songs, _ = self.state
            if not session.valid.is_set() or not session.drive.valid.is_set():
                return False
            valid = {row["id"] for row in [album, *artists, *songs]}
            if not ids or not all(item in valid for item in ids):
                return False
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for item in ids:
                self.starred[item] = stamp
            return True

    def publish(self, session, meta, artwork, files, refresh=False):
        sid = session.id
        cid = sid + ("-r1" if refresh else "")
        album_id = cid + "-album"
        meta = meta or {}
        first = meta.get(session.drive.tracks[0][0], {})
        album_name = first.get("album") or "Audio CD"
        album_artist = first.get("album_artist") or first.get("artist") or "Unknown Artist"
        year = str(first.get("date", ""))[:4]
        cover = cid + "-cover"
        artists = {}
        def artist_id(name):
            if name not in artists:
                artists[name] = cid + "-artist-" + str(len(artists)+1)
            return artists[name]
        aid = artist_id(album_artist)
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        songs = []
        resources = {}
        for n, start, end in session.drive.tracks:
            m = meta.get(n, {})
            name = m.get("artist") or album_artist
            track_id = cid + "-track-" + str(n)
            resource = files[f"/cd/{sid}/Track{n:02d}.wav"]
            resources[track_id] = resource
            song = dict(id=track_id, parent=album_id, albumId=album_id,
                        artistId=artist_id(name), title=m.get("title") or f"Track {n:02d}",
                        album=album_name, artist=name, track=n, isDir=False,
                        duration=round((end-start)/75), size=resource.size,
                        contentType="audio/wav", suffix="wav", bitRate=1411,
                        samplingRate=44100, bitDepth=16, channelCount=2,
                        discNumber=int(m.get("disc") or 1), created=created,
                        path=f"{cid}/Track{n:02d}.wav", type="music")
            if year.isdigit():
                song["year"] = int(year)
            if artwork:
                song["coverArt"] = cover
            songs.append(song)
        album = dict(id=album_id, name=album_name, artist=album_artist,
                     artistId=aid, songCount=len(songs),
                     duration=sum(s["duration"] for s in songs), created=created)
        if year.isdigit():
            album["year"] = int(year)
        if artwork:
            album["coverArt"] = cover
            ext = "jpg" if artwork[0] == "image/jpeg" else "png"
            resources[cover] = files[f"/cd/{sid}/folder.{ext}"]
        artist_rows = [dict(id=i, name=n, albumCount=1)
                       for n,i in artists.items()]
        with self.lock:
            if refresh:
                if self.state is None or self.state[0] is not session or not session.valid.is_set() or not session.drive.valid.is_set():
                    raise ValueError("Cannot refresh retired catalogue")
                # Existing queue items may still refer to the old cover ID.
                # Keep that address valid, but advertise the new ID for cache busting.
                old_cover = self.state[4].get(sid + "-cover")
                if artwork:
                    resources[sid + "-cover"] = resources[cover]
                elif old_cover is not None:
                    resources[sid + "-cover"] = old_cover
                if self.state[1]["id"] != sid + "-album":
                    raise ValueError("Catalogue already revised")
                # Preserve old streaming URLs and migrate album/track favourites.
                for song in songs:
                    old_id = sid + "-track-" + str(song["track"])
                    resources[old_id] = resources[song["id"]]
                self.starred = {row["id"]:self.starred[row["id"].replace("-r1-","-",1)]
                                for row in [album,*songs]
                                if row["id"].replace("-r1-","-",1) in self.starred}
            else:
                self.starred.clear()
            self.state = (session, album, artist_rows, songs, resources)

def server(catalogue, username, password, port=8765):
    if not username or not password:
        raise ValueError("OpenSubsonic requires non-empty username and password")
    def handler(base):
        class Handler(base):
            protocol_label = "OpenSubsonic"

            def log_request(self, code="-", size="-"):
                # Never print request lines or query strings: authentication parameters.
                print(f"OpenSubsonic HTTP {getattr(self, 'safe_command', '-')} status={code} item={getattr(self, 'safe_item', '-')}", flush=True)

            def log_message(self, fmt, *args):
                # Suppress BaseHTTPRequestHandler's raw request diagnostics.
                pass

            def log_error(self, fmt, *args):
                print("OpenSubsonic HTTP protocol error", flush=True)

            def do_OPTIONS(self):
                self.empty(405)

            def do_PROPFIND(self):
                self.empty(405)

            def do_HEAD(self):
                self.dispatch(False)

            def do_GET(self):
                self.dispatch(True)

            def dispatch(self, body):
                url = urlsplit(self.path)
                if not re.fullmatch(r"/rest/[A-Za-z0-9]+(?:\.view)?", url.path):
                    self.empty(404)
                    return
                command = url.path.split("/")[-1].removesuffix(".view")
                self.safe_command = command if len(command)<=64 else "-"
                try:
                    q = parse_qs(url.query, keep_blank_values=True, max_num_fields=128)
                    if any(len(q.get(k, []))>1 for k in ("u","s","t","p","apiKey")):
                        raise ValueError("Duplicate authentication parameters")
                except ValueError:
                    self.empty(400)
                    return
                def arg(name, default=""):
                    return q.get(name, [default])[0]
                def reply(payload=None, error=None):
                    result = dict(status="ok", version="1.16.1",
                                  type="Virtual Audio CD", serverVersion="1.3.0-dev.13",
                                  openSubsonic=True)
                    if error:
                        print(f"OpenSubsonic API error {command}: code={error[0]}; item={getattr(self, 'safe_item', '-')}", flush=True)
                        result.update(status="failed", error=dict(code=error[0], message=error[1]))
                    elif payload:
                        result.update(payload)
                    data = json.dumps({"subsonic-response":result}, ensure_ascii=False).encode()
                    self.send_response(200)
                    self.send_header("Content-Type","application/json; charset=utf-8")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(data)))
                    self.send_header("Connection","close")
                    self.end_headers()
                    self.close_connection=True
                    if body:
                        self.wfile.write(data)
                salt = arg("s")
                token = arg("t")
                expected = hashlib.md5((password+salt).encode(), usedforsecurity=False).hexdigest()
                # Token authentication only; never accept anonymous or plaintext requests.
                if not salt or len(salt)>256 or not re.fullmatch(r"[0-9a-f]{32}",token) or arg("u") != username or not hmac.compare_digest(token.encode(), expected.encode()):
                    reply(error=(40,"Wrong username or password"))
                    return
                state = catalogue.snapshot()
                album, artists, songs, resources = None, [], [], {}
                if state:
                    session, album, artists, songs, resources = state
                    if not session.valid.is_set() or not session.drive.valid.is_set():
                        album, artists, songs, resources = None, [], [], {}
                item_id = arg("id")
                # Only log our own opaque IDs, not arbitrary client input.
                self.safe_item = item_id if re.fullmatch(r"[0-9a-f]{12}(?:-r1)?-(?:album|cover|track-[0-9]+|artist-[0-9]+)", item_id) else "-"
                self.stream_label = f"{url.path} item={self.safe_item}"
                sid = session.id if album else "-"
                print(f"OpenSubsonic {command}: session={sid} tracks={len(songs)} item={self.safe_item}", flush=True)
                # Resolve old album/song requests only for this physical session.
                # Listings/search advertise the revised IDs exclusively.
                lookup_id = item_id
                if album and album["id"] == sid + "-r1-album":
                    if item_id == sid + "-album" or re.fullmatch(re.escape(sid)+r"-track-[0-9]+",item_id):
                        lookup_id = item_id.replace(sid+"-",sid+"-r1-",1)
                def page(rows, count, offset):
                    try:
                        n = max(0,min(500,int(arg(count,"500"))))
                        start = max(0,int(arg(offset,"0")))
                    except ValueError:
                        return []
                    return rows[start:start+n]
                def missing():
                    reply(error=(70,"Data not found"))
                if command == "ping":
                    reply()
                elif command == "getOpenSubsonicExtensions":
                    reply({"openSubsonicExtensions":[]})
                elif command == "getMusicFolders":
                    reply({"musicFolders":{"musicFolder":[{"id":1,"name":"Audio CD"}]}})
                elif command == "getArtists":
                    reply({"artists":{"ignoredArticles":"","index":[{"name":"CD","artist":artists}] if artists else []}})
                elif command == "getAlbumList2":
                    reply({"albumList2":{"album":page([album] if album else [],"size","offset")}})
                elif command == "getAlbum":
                    if album and lookup_id == album["id"]:
                        reply({"album":dict(album,song=songs)})
                    else:
                        missing()
                elif command == "getAlbumInfo2":
                    if album and lookup_id == album["id"]:
                        reply({"albumInfo":{}})
                    else:
                        missing()
                elif command == "getArtist":
                    artist = next((a for a in artists if a["id"] == item_id),None)
                    if artist:
                        reply({"artist":dict(artist,album=[album])})
                    else:
                        missing()
                elif command == "getArtistInfo2":
                    if any(a["id"] == item_id for a in artists):
                        reply({"artistInfo2":{"similarArtist":[]}})
                    else:
                        missing()
                elif command == "search3":
                    query = arg("query").strip('"').casefold()
                    def matches(row):
                        return not query or any(query in str(row.get(k,"")).casefold() for k in ("name","title","artist","album"))
                    reply({"searchResult3":{
                        "artist":page([a for a in artists if matches(a)],"artistCount","artistOffset"),
                        "album":page([album] if album and matches(album) else [],"albumCount","albumOffset"),
                        "song":page([s for s in songs if matches(s)],"songCount","songOffset")}})
                elif command == "getSong":
                    song = next((s for s in songs if s["id"] == lookup_id),None)
                    if song:
                        reply({"song":song})
                    else:
                        missing()
                elif command in ("stream","download","getCoverArt"):
                    valid_id = (item_id.endswith(("-cover","-cover-recovered")) if command == "getCoverArt" else "-track-" in item_id)
                    resource = resources.get(item_id) if valid_id else None
                    if resource is None:
                        if command == "getCoverArt":
                            missing()
                        else:
                            self.empty(404)
                    else:
                        self.send_file(body, item=resource)
                elif command == "getPlaylists":
                    reply({"playlists":{"playlist":[]}})
                elif command == "getInternetRadioStations":
                    reply({"internetRadioStations":{"internetRadioStation":[]}})
                elif command == "getPodcasts":
                    reply({"podcasts":{"channel":[]}})
                elif command == "getNewestPodcasts":
                    reply({"newestPodcasts":{"episode":[]}})
                elif command == "getStarred2":
                    reply({"starred2":{"artist":[a for a in artists if "starred" in a],
                                       "album":[album] if album and "starred" in album else [],
                                       "song":[s for s in songs if "starred" in s]}})
                elif command in ("star","unstar"):
                    ids = [item for key in ("id","albumId","artistId") for item in q.get(key,[])]
                    if album and album["id"] == sid + "-r1-album":
                        ids = [i.replace(sid+"-",sid+"-r1-",1) if i == sid+"-album" or re.fullmatch(re.escape(sid)+r"-track-[0-9]+",i) else i for i in ids]
                    if catalogue.set_starred(ids, command == "star"):
                        reply()
                    else:
                        missing()
                elif command == "getGenres":
                    reply({"genres":{"genre":[]}})
                elif command == "getLyrics":
                    missing()
                elif command in ("getSimilarSongs","getSimilarSongs2"):
                    reply({command.removeprefix("get")[0].lower()+command.removeprefix("get")[1:]:{"song":[]}})
                elif command == "getTopSongs":
                    reply({"topSongs":{"song":[]}})
                elif command == "scrobble":
                    reply()
                else:
                    reply(error=(0,"Unsupported operation"))
        return Handler
    return make_server({},port,handler_factory=handler)
