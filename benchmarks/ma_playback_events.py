"""Read-only MA WebSocket playback diagnostic. Requires aiohttp.
Token is prompted without echo, never logged. No optical drive access.
"""
import argparse
import asyncio
import getpass
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit
import aiohttp

def emit(kind, **fields):
    print(json.dumps({"timestamp":datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                      "kind":kind, **fields},ensure_ascii=False),flush=True)

def item_summary(item):
    if not isinstance(item,dict):
        return None
    media=item.get("media_item")
    media=media if isinstance(media,dict) else {}
    return {k:v for k,v in {
        "queue_item_id":item.get("queue_item_id"),
        "uri":item.get("uri") or media.get("uri"),
        "name":item.get("name") or media.get("name"),
        "provider":media.get("provider"),
        "item_id":media.get("item_id"),
        "provider_mappings":[{k:m.get(k) for k in ("provider_instance","provider_domain","item_id")}
                             for m in (media.get("provider_mappings") or []) if isinstance(m,dict)]
    }.items() if v is not None}

def queue_summary(q):
    return {**{k:q.get(k) for k in ("queue_id","display_name","active","state","current_index",
                                    "elapsed_time","elapsed_time_last_updated","playback_speed")},
            "current_item":item_summary(q.get("current_item")),
            "next_item":item_summary(q.get("next_item"))}

async def capture(url, token, queue_id):
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(url,heartbeat=20,max_msg_size=8*1024*1024) as ws:
            emit("connected")
            await ws.send_json({"message_id":"vacd-auth","command":"auth","args":{"token":token}})
            async with asyncio.timeout(15):
                while True:
                    msg=await ws.receive()
                    if msg.type!=aiohttp.WSMsgType.TEXT:
                        raise RuntimeError("Connection closed during authentication")
                    obj=json.loads(msg.data)
                    if obj.get("message_id")=="vacd-auth":
                        result=obj.get("result")
                        if not isinstance(result,dict) or result.get("authenticated") is not True:
                            raise RuntimeError("Authentication rejected")
                        break
            emit("authenticated")
            await ws.send_json({"message_id":"vacd-queues","command":"player_queues/all","args":{}})
            async for msg in ws:
                if msg.type!=aiohttp.WSMsgType.TEXT:
                    continue
                obj=json.loads(msg.data)
                if obj.get("message_id")=="vacd-queues":
                    result=obj.get("result")
                    if not isinstance(result,list):
                        emit("snapshot_failed",error_code=obj.get("error_code"))
                        continue
                    for q in result:
                        if isinstance(q,dict) and (not queue_id or q.get("queue_id")==queue_id):
                            emit("snapshot",queue=queue_summary(q))
                    continue
                event=obj.get("event")
                oid=obj.get("object_id")
                if queue_id and oid!=queue_id:
                    continue
                data=obj.get("data")
                if event in ("queue_updated","queue_added","queue_items_updated") and isinstance(data,dict):
                    emit(event,object_id=oid,queue=queue_summary(data))
                elif event=="queue_time_updated" and isinstance(data,(int,float)):
                    emit(event,object_id=oid,elapsed_time=data)
                elif event=="player_updated" and isinstance(data,dict):
                    state=data.get("state")
                    state=state if isinstance(state,dict) else data
                    media=state.get("current_media")
                    media=media if isinstance(media,dict) else {}
                    emit(event,object_id=oid,playback_state=state.get("playback_state"),
                         active_source=state.get("active_source"),
                         current_media={k:media.get(k) for k in ("uri","queue_id","queue_item_id","title")})
            emit("disconnected")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--url",required=True,help="ws://MA_HOST:8095/ws or wss://...")
    p.add_argument("--queue",help="Optional exact queue ID")
    args=p.parse_args()
    u=urlsplit(args.url)
    if u.scheme not in ("ws","wss") or not u.hostname or u.username or u.password or u.query or u.fragment:
        p.error("Use a WebSocket URL without credentials or query parameters")
    token=getpass.getpass("MA access token: ")
    if not token.strip():
        p.error("Empty token")
    try:
        asyncio.run(capture(args.url,token,args.queue))
    except KeyboardInterrupt:
        emit("stopped")
    except Exception as exc:
        emit("capture_failed",error_type=type(exc).__name__)
        raise SystemExit(1) from None

if __name__=="__main__":
    main()
