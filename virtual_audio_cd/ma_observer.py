"""Optional read-only MA observer. No scheduler calls or audio control."""
import asyncio
import json
import re
import time
from threading import Event, Lock, Thread
from urllib.parse import urlsplit

ITEM=re.compile(r"[0-9a-f]{12}(?:-r1)?-track-[0-9]+")
def canonical(value):
    if isinstance(value,str) and ITEM.fullmatch(value):
        return value.replace("-r1-track-","-track-")
    return None

def identity(item):
    if not isinstance(item,dict):
        return None
    media=item.get("media_item")
    if not isinstance(media,dict):
        return None
    provider=media.get("provider","")
    if isinstance(provider,str) and provider.startswith("opensubsonic--"):
        return canonical(media.get("item_id"))
    return None

class Observer:
    def __init__(self,url="",token="",scheduling=False):
        self.url,self.token=url,token
        self.scheduling=scheduling
        self.probe_started={}
        self.intent_epoch=0
        self.lock=Lock()
        self.stop=Event()
        self.queues={}
        self.requests={}
        self.ready=False
        self.last=None
        self.worker=None

    def clear(self):
        with self.lock:
            self.ready=False
            self.queues.clear()
            self.report()

    def queue(self,data):
        if not isinstance(data,dict):
            return
        q=data.get("queue_id")
        if not isinstance(q,str) or not q or len(q)>256:
            return
        with self.lock:
            if q not in self.queues and len(self.queues)>=256:
                return
            previous=self.queues.get(q)
            self.queues[q]=(identity(data.get("current_item")),
                            identity(data.get("next_item")),
                            data.get("state"),data.get("active") is True)
            if previous!=self.queues[q]:
                self.intent_epoch+=1
            self.report()

    def begin(self,token,item,reason):
        with self.lock:
            self.requests[token]=(canonical(item),reason)
            if reason=="header_probe":
                self.probe_started[token]=time.monotonic()
            self.report()

    def finish(self,token):
        with self.lock:
            self.requests.pop(token,None)
            self.probe_started.pop(token,None)
            self.report()

    def decision(self):
        if not self.ready:
            return None,"offline"
        active=[v for v in self.queues.values() if v[3] and v[2] in ("playing","paused")]
        if len(active)!=1:
            return None,"ambiguous_or_idle"
        item,_,state,_=active[0]
        if not item or state!="playing":
            return None,"not_playing_vacd"
        matches=[t for t,(i,r) in self.requests.items() if i==item and r in ("audio_start","distant_same_track_seek")]
        if not matches:
            if self.scheduling:
                probes=[t for t,(i,r) in self.requests.items() if i==item and r=="header_probe" and time.monotonic()-self.probe_started.get(t,0)<15]
                if probes:
                    return max(probes),"initial_matching_probe"
            return None,"await_audio"
        return max(matches),"current_item_match"

    def scheduling_choice(self):
        """Snapshot only; never call scheduler from observer lock."""
        with self.lock:
            if not self.scheduling or not self.ready:
                return False,None
            active=[v for v in self.queues.values() if v[3] and v[2] in ("playing","paused")]
            if len(active)>1:
                return False,None
            return True,self.decision()[0]

    def report(self):
        choice=self.decision()
        if choice!=self.last:
            self.last=choice
            print(f"MA_OBSERVE proposed={choice[0]} reason={choice[1]} observation_only={str(not self.scheduling).lower()}",flush=True)

    async def connect(self):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.ws_connect(self.url,heartbeat=15,max_msg_size=8*1024*1024) as ws:
                await ws.send_json({"message_id":"auth","command":"auth","args":{"token":self.token}})
                async with asyncio.timeout(15):
                    while True:
                        msg=await ws.receive()
                        if msg.type!=aiohttp.WSMsgType.TEXT:
                            raise RuntimeError("auth closed")
                        obj=json.loads(msg.data)
                        if obj.get("message_id")=="auth":
                            result=obj.get("result")
                            if not isinstance(result,dict) or result.get("authenticated") is not True:
                                raise RuntimeError("auth rejected")
                            break
                await ws.send_json({"message_id":"queues","command":"player_queues/all","args":{}})
                deadline=time.monotonic()+15
                while not self.stop.is_set():
                    try:
                        msg=await ws.receive(timeout=1)
                    except asyncio.TimeoutError:
                        if not self.ready and time.monotonic()>deadline:
                            raise RuntimeError("snapshot timeout")
                        continue
                    if msg.type!=aiohttp.WSMsgType.TEXT:
                        break
                    obj=json.loads(msg.data)
                    if obj.get("message_id")=="queues":
                        result=obj.get("result")
                        if not isinstance(result,list):
                            raise RuntimeError("snapshot rejected")
                        for q in result:
                            self.queue(q)
                        with self.lock:
                            self.ready=True
                            self.report()
                        print("MA_OBSERVE authenticated; snapshot received; observation_only=true",flush=True)
                    elif obj.get("event") in ("queue_updated","queue_added","queue_items_updated"):
                        self.queue(obj.get("data"))

    def run(self):
        while not self.stop.is_set():
            try:
                asyncio.run(self.connect())
            except Exception as exc:
                print(f"MA_OBSERVE connection unavailable: {type(exc).__name__}",flush=True)
            finally:
                self.clear()
            self.stop.wait(10)

    def start(self):
        u=urlsplit(self.url)
        if u.scheme not in ("ws","wss") or not u.hostname or u.username or u.password or u.query or u.fragment or not self.token.strip():
            raise ValueError("Invalid MA observation URL or token")
        self.worker=Thread(target=self.run,daemon=True)
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=2)
        self.clear()

observer=None
