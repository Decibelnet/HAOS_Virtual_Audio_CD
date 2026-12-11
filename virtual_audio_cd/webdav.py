"""Minimal read-only WebDAV endpoint for a single inserted audio disc."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, urlsplit, quote
from xml.etree import ElementTree as ET
from email.utils import formatdate
import re
import time
import hashlib
import select
from scheduler import stream_disconnect_check
import read_diagnostics as diag
import ma_observer
from threading import BoundedSemaphore, Lock
from collections import OrderedDict
from dataclasses import dataclass

MAX_CONNECTIONS=32
MAX_TARGET=8192

def disconnected_socket(connection):
    """Only definitive socket hangup/error; a TCP write-half-close is legal."""
    poll=select.poll()
    mask=select.POLLERR|select.POLLHUP|select.POLLNVAL
    poll.register(connection,mask)
    return any(events & mask for _,events in poll.poll(0))

@dataclass
class ReserveObservation:
    header: int
    first_pcm: float | None = None
    pcm_bytes: int = 0

    def delivered(self, start, count, now):
        pcm=max(0,start+count-max(start,self.header))
        if pcm:
            if self.first_pcm is None:
                self.first_pcm=now
            self.pcm_bytes+=pcm

    def estimate(self, now):
        elapsed=max(0.,now-self.first_pcm) if self.first_pcm is not None else 0.
        seconds=self.pcm_bytes/176400
        reserve=max(0.,seconds-elapsed-1.)
        state="recovery" if reserve<8 else "build" if reserve<15 else "healthy"
        return seconds,elapsed,reserve,state

class StreamInference:
    """Bounded observation-only request registry; never controls scheduling."""
    def __init__(self):
        self.lock=Lock()
        self.active={}
        self.recent=OrderedDict()
        self.serial=0
        self.reserves={}
        self.preferred={}
        self.enabled=set()

    def begin(self, session, track, client, start, end, size, header, now, priority_enabled=False):
        key=(session,track,client)
        offset=max(0,start-header)/176400
        with self.lock:
            self.serial+=1
            token=self.serial
            for k,t in list(self.recent.items()):
                if now-t>15:
                    del self.recent[k]
            older=any(k==key and e for k,e in self.active.values())
            if start<=header+176400:
                self.recent[key]=now
                self.recent.move_to_end(key)
                while len(self.recent)>128:
                    self.recent.popitem(last=False)
                reason="header_probe" if start<header else "audio_start"
            elif offset<30:
                reason="short_seek"
            elif end!=size-1:
                reason="bounded_range"
            elif not older:
                reason="no_older_stream"
            elif key not in self.recent:
                reason="no_recent_probe"
            else:
                reason="distant_same_track_seek"
            self.active[token]=(key,end==size-1 and end-start+1>=176400)
            if reason=="distant_same_track_seek":
                self.recent.pop(key,None)
                self.preferred[key]=token
            self.reserves[token]=ReserveObservation(header)
            if priority_enabled:
                self.enabled.add(token)
            return token,reason,offset

    def delivered(self, token, start, count, now):
        with self.lock:
            observation=self.reserves.get(token)
            if observation is not None:
                observation.delivered(start,count,now)

    def scheduling_state(self, token, now):
        observer=ma_observer.observer
        authoritative,chosen=observer.scheduling_choice() if observer is not None else (False,None)
        with self.lock:
            if authoritative:
                entry=self.active.get(token)
                target=self.active.get(chosen)
                if (entry is None or not entry[1] or target is None or not target[1]
                        or token not in self.enabled or chosen not in self.enabled
                        or chosen not in self.reserves):
                    return None
                key=entry[0]
                if (key[0],key[2])!=(target[0][0],target[0][2]):
                    return None
                # Only one HTTP client in the disc session may be associated
                # with MA. Multiple clients cannot be resolved safely.
                if any(k[0]==key[0] and k[2]!=key[2] for k,_ in self.active.values()):
                    return None
                return (key[0],key[2]),chosen,self.reserves[chosen].estimate(now)[2]
            entry=self.active.get(token)
            if entry is None or not entry[1]:
                return None
            key=entry[0]
            preferred=self.preferred.get(key)
            if preferred is None:
                return None
            return key,preferred,self.reserves[preferred].estimate(now)[2]

    def snapshot(self, now):
        with self.lock:
            return [(token,self.reserves[token].estimate(now))
                    for token in self.preferred.values() if token in self.reserves]

    def is_enabled(self, token):
        with self.lock:
            return token in self.enabled

    def finish(self, token):
        with self.lock:
            self.enabled.discard(token)
            entry=self.active.pop(token,None)
            self.reserves.pop(token,None)
            if entry is not None and self.preferred.get(entry[0])==token:
                del self.preferred[entry[0]]
                return True
            return False

DAV="{DAV:}"
ET.register_namespace("D","DAV:")

def make_server(files, port=8765, host="0.0.0.0", metrics=None, handler_factory=None, max_connections=MAX_CONNECTIONS):
    if max_connections < 1:
        raise ValueError("max_connections must be positive")
    inference=StreamInference()
    slots=BoundedSemaphore(max_connections)
    stamp=formatdate(time.time(),usegmt=True)
    session=str(time.time_ns())
    class Handler(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.1"
        protocol_label="WebDAV"
        def setup(self):
            super().setup()
            self.connection.settimeout(30)
        def parse_request(self):
            if not super().parse_request():
                return False
            # One request per connection; no request bodies except bounded PROPFIND.
            self.close_connection=True
            if len(self.path)>MAX_TARGET:
                self.empty(414)
                return False
            try:
                target=urlsplit(self.path)
                if target.scheme or target.netloc or not self.path.startswith("/") or target.fragment:
                    raise ValueError("Invalid request target")
                lengths=self.headers.get_all("Content-Length",[])
                if len(lengths)>1 or self.headers.get("Transfer-Encoding") is not None:
                    raise ValueError("Ambiguous request framing")
                if lengths and not re.fullmatch(r"[0-9]{1,10}",lengths[0]):
                    raise ValueError("Invalid Content-Length")
                length=int(lengths[0]) if lengths else 0
                if length>(65536 if self.command=="PROPFIND" else 0):
                    raise ValueError("Unexpected request body")
            except ValueError:
                self.empty(400)
                return False
            return True
        def handle_expect_100(self):
            self.empty(417)
            return False
        def log_request(self,code="-",size="-"):
            print(f"{self.protocol_label} HTTP status={code}",flush=True)
        def log_message(self,fmt,*args):
            pass
        def log_error(self,fmt,*args):
            print(f"{self.protocol_label} HTTP protocol error",flush=True)
        def path_key(self):
            return unquote(urlsplit(self.path).path)
        def resource(self):
            path=self.path_key()
            return self.snapshot().get(path)
        def snapshot(self):
            return files.snapshot() if hasattr(files,"snapshot") else files
        def empty(self,status,headers=()):
            self.send_response(status)
            for key,value in headers:
                self.send_header(key,value)
            self.send_header("Content-Length","0")
            self.send_header("Connection","close")
            self.close_connection=True
            self.end_headers()
        def do_OPTIONS(self):
            self.empty(200,[("DAV","1"),("Allow","OPTIONS, PROPFIND, GET, HEAD")])
        def do_PROPFIND(self):
            path=self.path_key()
            depth=self.headers.get("Depth","infinity")
            try:
                length=int(self.headers.get("Content-Length","0"))
                if not 0<=length<=65536 or self.headers.get("Transfer-Encoding"):
                    raise ValueError()
                if length and len(self.rfile.read(length))!=length:
                    raise ValueError("Incomplete request body")
            except (ValueError,OSError):
                self.close_connection=True
                self.empty(400)
                return
            snapshot=self.snapshot()
            dirs={"/","/cd/"}
            for key in snapshot:
                parts=key.strip("/").split("/")
                for i in range(1,len(parts)):
                    dirs.add("/"+"/".join(parts[:i])+"/")
            if path.rstrip("/")+"/" in dirs:
                path=path.rstrip("/")+"/"
            if path not in dirs and path not in snapshot:
                self.empty(404)
                return
            if depth not in ("0","1"):
                self.empty(403)
                return
            paths=[path]
            if depth=="1":
                if path in dirs:
                    paths.extend(sorted(k for k in dirs.union(snapshot) if k!=path and k.startswith(path) and "/" not in k[len(path):].rstrip("/")))
            root=ET.Element(DAV+"multistatus")
            for key in paths:
                item=snapshot.get(key)
                res=ET.SubElement(root,DAV+"response")
                ET.SubElement(res,DAV+"href").text=quote("/cd/" if key=="/cd" else key,safe="/")
                propstat=ET.SubElement(res,DAV+"propstat")
                prop=ET.SubElement(propstat,DAV+"prop")
                ET.SubElement(prop,DAV+"displayname").text=key.rstrip("/").split("/")[-1] or "Virtual Audio CD"
                kind=ET.SubElement(prop,DAV+"resourcetype")
                if item is None:
                    ET.SubElement(kind,DAV+"collection")
                else:
                    ET.SubElement(prop,DAV+"getcontentlength").text=str(item.size)
                    ET.SubElement(prop,DAV+"getcontenttype").text=getattr(item,"content_type","audio/wav")
                    ET.SubElement(prop,DAV+"getetag").text='"'+hashlib.sha256((session+key).encode()).hexdigest()+'"'
                ET.SubElement(prop,DAV+"getlastmodified").text=stamp
                ET.SubElement(propstat,DAV+"status").text="HTTP/1.1 200 OK"
            body=ET.tostring(root,encoding="utf-8",xml_declaration=True)
            self.send_response(207)
            self.send_header("Content-Type","application/xml; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_HEAD(self):
            self.send_file(False)
        def do_GET(self):
            self.send_file(True)
        def send_file(self,body,item=None):
            if item is None:
                item=self.resource()
            if item is None:
                self.empty(404)
                return
            try:
                if hasattr(item,"check"):
                    item.check()
            except OSError:
                self.empty(404)
                return
            size=item.size
            start,end=0,size-1
            status=200
            range_header=self.headers.get("Range")
            if range_header:
                m=re.fullmatch(r"bytes=(\d*)-(\d*)",range_header)
                try:
                    if not m or not any(m.groups()):
                        raise ValueError()
                    a,b=m.groups()
                    if a:
                        start=int(a)
                        end=min(size-1,int(b)) if b else size-1
                    else:
                        start=max(0,size-int(b))
                    if start>end or start>=size:
                        raise ValueError()
                    status=206
                except ValueError:
                    self.empty(416,[("Content-Range",f"bytes */{size}")])
                    return
            # Streaming reads stay bounded. Close after each response.
            self.send_response(status)
            self.send_header("Content-Type",getattr(item,"content_type","audio/wav"))
            self.send_header("Accept-Ranges","bytes")
            self.send_header("Content-Length",str(end-start+1))
            self.send_header("Last-Modified",stamp)
            self.send_header("Connection","close")
            if status==206:
                self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
            self.end_headers()
            self.close_connection=True
            if not body:
                return
            label=getattr(self,"stream_label",self.path_key())
            requested=start
            sent=0
            begun=time.monotonic()
            first=None
            print(f"{self.protocol_label} GET {label} status={status}: range={requested}-{end}, size={size}",flush=True)
            traced=diag.enabled and getattr(item,"content_type","audio/wav")=="audio/wav"
            if traced:
                diag.stream_started()
            infer_token=None
            priority_enabled=bool(getattr(getattr(item,"session",None),"playback_priority",False))
            outcome="error"
            try:
                if (traced or priority_enabled or ma_observer.observer is not None) and self.protocol_label=="OpenSubsonic" and getattr(item,"content_type","audio/wav")=="audio/wav":
                    try:
                        session=item.session
                        wav=item.wav
                        header=len(wav.header)
                        base=getattr(wav,"wav",wav)
                        infer_token,reason,offset=inference.begin(session.id,base.start,self.client_address[0],start,end,size,header,time.monotonic(),priority_enabled)
                        if ma_observer.observer is not None:
                            try:
                                ma_observer.observer.begin(infer_token,getattr(self,"safe_item",""),reason)
                            except Exception:
                                print("MA_OBSERVE request unavailable",flush=True)
                        role="priority_candidate" if reason=="distant_same_track_seek" else "normal"
                        print(f"STREAM_INFER id={infer_token} role={role} reason={reason} session={session.id} track_lsn={base.start} offset_seconds={offset:.3f} range={start}-{end}",flush=True)
                        if role=="priority_candidate":
                            print(f"STREAM_RESERVE preferred={infer_token} observation_only={str(not priority_enabled).lower()}",flush=True)
                    except Exception:
                        print("STREAM_INFER unavailable",flush=True)
                while start<=end:
                    count=min(65536,end-start+1)
                    t=time.monotonic() if metrics or traced else 0
                    if getattr(getattr(item,"session",None),"cancel_disconnected_streams",False):
                        with stream_disconnect_check(lambda:disconnected_socket(self.connection),
                                (inference,infer_token) if priority_enabled and infer_token is not None else None):
                            data=item.read_at(start,count)
                    else:
                        data=item.read_at(start,count)
                    if traced:
                        diag.observe("http_read",time.monotonic()-t,count)
                    if metrics:
                        metrics.add("HTTP data read",time.monotonic()-t)
                    if len(data)!=count:
                        raise OSError("Short virtual WAV read")
                    if first is None:
                        first=time.monotonic()-begun
                        if traced:
                            diag.observe("http_first_data",first)
                        print(f"{self.protocol_label} first data {label}: {first:.3f}s",flush=True)
                    t=time.monotonic() if metrics else 0
                    self.wfile.write(data)
                    if metrics:
                        metrics.add("HTTP socket write",time.monotonic()-t)
                    sent+=count
                    if infer_token is not None:
                        inference.delivered(infer_token,start,count,time.monotonic())
                    start+=count
            except (BrokenPipeError,ConnectionResetError) as exc:
                outcome="disconnected"
                print(f"{self.protocol_label} client disconnected {label}: sent={sent}/{end-requested+1}, elapsed={time.monotonic()-begun:.3f}s",flush=True)
            except (OSError,ValueError) as exc:
                print(f"{self.protocol_label} stream error {label}: sent={sent}, {exc}",flush=True)
            else:
                outcome="complete"
                print(f"{self.protocol_label} transfer complete {label}: sent={sent}, elapsed={time.monotonic()-begun:.3f}s",flush=True)
            finally:
                if infer_token is not None:
                    if ma_observer.observer is not None:
                        try:
                            ma_observer.observer.finish(infer_token)
                        except Exception:
                            print("MA_OBSERVE cleanup unavailable",flush=True)
                    if inference.finish(infer_token):
                        print(f"STREAM_RESERVE cleared={infer_token} reason={outcome} observation_only={str(not priority_enabled).lower()}",flush=True)
                    print(f"STREAM_INFER id={infer_token} ended={outcome} sent={sent}",flush=True)
                if traced:
                    diag.stream_ended()
    class Server(ThreadingHTTPServer):
        last_reserve_log=0.
        def service_actions(self):
            now=time.monotonic()
            if diag.enabled and now-self.last_reserve_log>=2.0:
                self.last_reserve_log=now
                for token,(pcm,elapsed,reserve,state) in inference.snapshot(now):
                    print(f"STREAM_RESERVE id={token} pcm_written_s={pcm:.3f} elapsed_s={elapsed:.3f} estimated_reserve_s={reserve:.3f} state={state} observation_only={str(not inference.is_enabled(token)).lower()}",flush=True)
        daemon_threads=False
        block_on_close=True
        allow_reuse_address=True
        def process_request(self,request,client_address):
            if not slots.acquire(blocking=False):
                try:
                    request.settimeout(0.1)
                    request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\nRetry-After: 1\r\n\r\n")
                except OSError:
                    pass
                finally:
                    self.shutdown_request(request)
                return
            try:
                super().process_request(request,client_address)
            except BaseException:
                slots.release()
                raise
        def process_request_thread(self,request,client_address):
            try:
                super().process_request_thread(request,client_address)
            finally:
                slots.release()
        def handle_error(self,request,client_address):
            print("HTTP handler failed",flush=True)
    return Server((host,port),handler_factory(Handler) if handler_factory else Handler)

def serve(files, port=8765):
    with make_server(files,port) as httpd:
        print(f"WebDAV ready: port={port}, path=/cd/, tracks={len(files)}",flush=True)
        httpd.serve_forever()
