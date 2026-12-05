"""Optional read-only Home Assistant MQTT discovery; all I/O off playback thread."""
import json
import os
import socket
import threading
import urllib.request

FIELDS={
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
        self.state={**EMPTY,"drive_state":"unknown","drive_connected":"OFF","disc_present":None}
        self.thread=None
        if enabled:
            self.thread=threading.Thread(target=self.run,daemon=True,name="vacd-mqtt")
            self.thread.start()
    def update(self,**values):
        if not self.enabled:
            return
        with self.lock:
            if all(self.state.get(k)==v for k,v in values.items()):
                return
            self.state.update(values)
            self.changed.set()
    def clear(self):
        self.update(**EMPTY)
    def close(self):
        self.stop.set()
        self.changed.set()
        if self.thread:
            self.thread.join(timeout=2)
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
                               "manufacturer":"Decibelnet","model":"Virtual Audio CD","sw_version":"0.2.17"}}
                if component=="binary_sensor":
                    cfg.update(payload_on="ON",payload_off="OFF")
                if key=="disc_duration":
                    cfg.update(device_class="duration",unit_of_measurement="s",suggested_display_precision=0)
                if key=="album_id":
                    cfg["entity_category"]="diagnostic"
                enums={"drive_state":["unknown","no_info","no_disc","tray_open","drive_not_ready","disc_ok","disconnected","error"],
                       "musicbrainz_status":["idle","searching","retrieved","cached","not_found","ambiguous","service_unavailable","timeout","error","disabled","busy"],
                       "metadata_source":["none","musicbrainz","generic"]}
                if key in enums:
                    cfg.update(device_class="enum",options=enums[key])
                client.publish(f"homeassistant/{component}/{node}/{key}/config",json.dumps(cfg),qos=1,retain=True)
        def snapshot(client):
            with self.lock:
                state=dict(self.state)
            client.publish(state_topic,json.dumps(state),qos=1,retain=True)
        while not self.stop.is_set():
            client=None
            try:
                token=os.environ["SUPERVISOR_TOKEN"]
                req=urllib.request.Request("http://supervisor/services/mqtt",
                                           headers={"Authorization":"Bearer "+token})
                with urllib.request.urlopen(req,timeout=5) as response:
                    service=json.load(response)
                broker=service["data"]
                client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=node)
                if broker.get("username"):
                    client.username_pw_set(broker["username"],broker.get("password"))
                client.will_set(availability,"offline",qos=1,retain=True)
                def connected(c,userdata,flags,reason,properties):
                    if reason.is_failure:
                        print("MQTT companion connection rejected",flush=True)
                        return
                    discover(c)
                    snapshot(c)
                    c.publish(availability,"online",qos=1,retain=True)
                    print("MQTT companion connected; discovery published",flush=True)
                def message(c,userdata,msg):
                    if msg.topic=="homeassistant/status" and msg.payload==b"online":
                        discover(c)
                        snapshot(c)
                        c.publish(availability,"online",qos=1,retain=True)
                client.on_connect=connected
                client.on_message=message
                # Subscribe on each connection including broker recovery.
                def on_connect(c,u,f,r,p):
                    connected(c,u,f,r,p)
                    if not r.is_failure:
                        c.subscribe("homeassistant/status",qos=1)
                client.on_connect=on_connect
                client.connect(broker["host"],int(broker["port"]),keepalive=20)
                client.loop_start()
                while not self.stop.is_set():
                    if self.changed.wait(1):
                        self.changed.clear()
                        if client.is_connected():
                            snapshot(client)
                if client.is_connected():
                    client.publish(availability,"offline",qos=1,retain=True).wait_for_publish(timeout=1)
            except Exception as exc:
                # Never print service credentials or token.
                print(f"MQTT companion unavailable: {type(exc).__name__}; retrying",flush=True)
            finally:
                if client is not None:
                    client.disconnect()
                    client.loop_stop()
            self.stop.wait(10)
