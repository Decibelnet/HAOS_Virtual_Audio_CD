"""Optional read-only Home Assistant MQTT discovery; all I/O off playback thread."""
import json
import os
import socket
import threading
import time
import urllib.request

FIELDS={
    "server_url":("OpenSubsonic server URL","sensor","mdi:server-network"),
    "drive_state":("Drive state","sensor","mdi:disc-player"),
    "drive_connected":("Drive connected","binary_sensor","mdi:usb"),
    "disc_present":("Disc present","binary_sensor","mdi:disc"),
    "audio_cd_present":("Audio CD present","binary_sensor","mdi:music"),
    "catalogue_ready":("Catalogue ready","binary_sensor","mdi:playlist-check"),
    "musicbrainz_status":("MusicBrainz status","sensor","mdi:database-search"),
    "album":("Album","sensor","mdi:album"),
    "album_id":("Album ID","sensor","mdi:identifier"),
    "artist":("Artist","sensor","mdi:account-music"),
    "track_count":("Audio tracks","sensor","mdi:format-list-numbered"),
    "artwork_available":("Artwork available","binary_sensor","mdi:image"),
    "metadata_source":("Metadata source","sensor","mdi:tag"),
    "disc_duration":("Disc duration","sensor","mdi:timer-outline"),
}
EMPTY={"audio_cd_present":"OFF","catalogue_ready":"OFF","musicbrainz_status":"idle",
       "album":None,"album_id":None,"artist":None,"track_count":0,"artwork_available":"OFF",
       "metadata_source":"none","disc_duration":None}

def metadata_status(meta,reason):
    if meta:
        return "cached" if "cache" in reason else "retrieved"
    if "ambiguous" in reason:
        return "ambiguous"
    if reason=="no exact match":
        return "not_found"
    if "transient retries" in reason or "retry exceeds deadline" in reason:
        return "service_unavailable"
    if "deadline" in reason:
        return "timeout"
    return "error"

class Companion:
    def __init__(self,enabled):
        self.enabled=enabled
        self.lock=threading.Lock()
        self.changed=threading.Event()
        self.stop=threading.Event()
        self.state={**EMPTY,"server_url":f"http://{socket.gethostname()}:8765","drive_state":"unknown","drive_connected":"OFF","disc_present":None}
        self.thread=None
        if enabled:
            self.thread=threading.Thread(target=self.run,daemon=True,name="vacd-mqtt")
            self.thread.start()
    def update(self,**values):
        if not self.enabled:
            return
        with self.lock:
            if self.stop.is_set():
                return
            if all(self.state.get(k)==v for k,v in values.items()):
                return
            self.state.update(values)
            self.changed.set()
    def clear(self):
        self.update(**EMPTY)
    def close(self):
        with self.lock:
            self.stop.set()
            self.changed.set()
        if self.thread:
            self.thread.join(timeout=2)
            if self.thread.is_alive():
                print("MQTT companion shutdown pending; network worker is daemonized",flush=True)
    def take_snapshot(self):
        # Clear the wakeup under the same lock as updates; no lost state change.
        with self.lock:
            self.changed.clear()
            return dict(self.state)
    def run(self):
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            print("MQTT companion unavailable: MQTT library missing",flush=True)
            return
        # Stable per-app identity, independent of disc and optical device.
        node="vacd_"+socket.gethostname().replace("-","_")
        base="vacd/"+node
        availability=base+"/availability"
        state_topic=base+"/state"
        def discover(client):
            for key,(name,component,icon) in FIELDS.items():
                cfg={"name":name,"unique_id":node+"_"+key,"state_topic":state_topic,
                     "value_template":"{{ value_json."+key+" }}",
                     "availability_topic":availability,"icon":icon,
                     "device":{"identifiers":[node],"name":"Virtual Audio CD",
                               "manufacturer":"Decibelnet","model":"Virtual Audio CD","sw_version":"1.3.0-dev.14"}}
                if component=="binary_sensor":
                    cfg.update(payload_on="ON",payload_off="OFF")
                if key=="disc_duration":
                    cfg.update(device_class="duration",unit_of_measurement="s",suggested_display_precision=0)
                if key in ("album_id","server_url"):
                    cfg["entity_category"]="diagnostic"
                enums={"drive_state":["unknown","no_info","no_disc","tray_open","drive_not_ready","disc_ok","disconnected","error"],
                       "musicbrainz_status":["idle","searching","retrieved","cached","not_found","ambiguous","service_unavailable","timeout","error","disabled","busy"],
                       "metadata_source":["none","musicbrainz","generic"]}
                if key in enums:
                    cfg.update(device_class="enum",options=enums[key])
                info=client.publish(f"homeassistant/{component}/{node}/{key}/config",json.dumps(cfg),qos=1,retain=True)
                if info.rc!=mqtt.MQTT_ERR_SUCCESS:
                    raise OSError("MQTT discovery publish failed")
        def snapshot(client):
            return client.publish(state_topic,json.dumps(self.take_snapshot()),qos=1,retain=True)
        while not self.stop.is_set():
            client=None
            try:
                token=os.environ["SUPERVISOR_TOKEN"]
                req=urllib.request.Request("http://supervisor/services/mqtt",
                                           headers={"Authorization":"Bearer "+token})
                with urllib.request.urlopen(req,timeout=5) as response:
                    raw=response.read(65537)
                    if len(raw)>65536:
                        raise ValueError("MQTT service response too large")
                    service=json.loads(raw)
                broker=service["data"]
                if self.stop.is_set():
                    return
                client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=node,reconnect_on_failure=False)
                client.connect_timeout=5
                client.max_queued_messages_set(32)
                client.max_inflight_messages_set(10)
                if broker.get("username"):
                    client.username_pw_set(broker["username"],broker.get("password"))
                client.will_set(availability,"offline",qos=1,retain=True)
                connected=threading.Event()
                lost=threading.Event()
                rediscover=threading.Event()
                def on_connect(c,u,f,r,p):
                    if r.is_failure:
                        print("MQTT companion connection rejected",flush=True)
                        lost.set()
                    else:
                        connected.set()
                    self.changed.set()
                def on_disconnect(c,u,f,r,p):
                    lost.set()
                    self.changed.set()
                def message(c,u,msg):
                    if msg.topic=="homeassistant/status" and msg.payload==b"online":
                        rediscover.set()
                        self.changed.set()
                client.on_connect=on_connect
                client.on_disconnect=on_disconnect
                client.on_message=message
                client.connect(broker["host"],int(broker["port"]),keepalive=20)
                client.loop_start()
                deadline=time.monotonic()+5
                while not self.stop.is_set() and not lost.is_set() and not connected.is_set():
                    if time.monotonic()>=deadline:
                        raise TimeoutError("MQTT CONNACK timeout")
                    self.stop.wait(0.1)
                if connected.is_set() and not lost.is_set() and not self.stop.is_set():
                    info=client.publish(availability,"offline",qos=1,retain=True)
                    info.wait_for_publish(timeout=1)
                    if not info.is_published():
                        raise TimeoutError("MQTT availability acknowledgement")
                    if client.subscribe("homeassistant/status",qos=1)[0]!=mqtt.MQTT_ERR_SUCCESS:
                        raise OSError("MQTT birth subscription failed")
                    rediscover.set()
                    while not self.stop.is_set() and not lost.is_set():
                        if rediscover.is_set():
                            rediscover.clear()
                            discover(client)
                            if self.stop.is_set() or lost.is_set():
                                break
                            info=snapshot(client)
                            # Acknowledge the current retained state before online.
                            info.wait_for_publish(timeout=1)
                            if not info.is_published():
                                raise TimeoutError("MQTT state acknowledgement")
                            if self.stop.is_set() or lost.is_set():
                                break
                            info=client.publish(availability,"online",qos=1,retain=True)
                            info.wait_for_publish(timeout=1)
                            if not info.is_published():
                                raise TimeoutError("MQTT availability acknowledgement")
                            print("MQTT companion connected; discovery published",flush=True)
                        elif self.changed.is_set():
                            info=snapshot(client)
                            info.wait_for_publish(timeout=1)
                            if not info.is_published():
                                raise TimeoutError("MQTT state acknowledgement")
                        # Events are hints; rediscovery and disconnect are checked
                        # independently, even if a snapshot cleared the wakeup.
                        self.changed.wait(0.5)
                if lost.is_set() and not self.stop.is_set():
                    print("MQTT companion disconnected; refreshing broker service",flush=True)
            except Exception as exc:
                # Never print service credentials or token.
                print(f"MQTT companion unavailable: {type(exc).__name__}; retrying",flush=True)
            finally:
                if client is not None:
                    try:
                        if client.is_connected():
                            info=client.publish(availability,"offline",qos=1,retain=True)
                            info.wait_for_publish(timeout=1)
                    except Exception:
                        print("MQTT companion offline publication incomplete",flush=True)
                    try:
                        client.disconnect()
                    except Exception:
                        print("MQTT companion disconnect incomplete",flush=True)
                    finally:
                        client.loop_stop()
            self.stop.wait(10)
