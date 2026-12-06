"""Offline companion tests with a scripted MQTT client and Supervisor."""
import io
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from companion import Companion, FIELDS

class CompanionTests(unittest.TestCase):
    def instance(self):
        c=Companion(False)
        c.enabled=True
        return c

    def test_server_url_survives_disc_changes(self):
        with patch("companion.socket.gethostname",return_value="5ec651ff-virtual-audio-cd"):
            c=self.instance()
        expected="http://5ec651ff-virtual-audio-cd:8765"
        self.assertEqual(c.take_snapshot()["server_url"],expected)
        c.update(album="Test",catalogue_ready="ON")
        c.clear()
        self.assertEqual(c.take_snapshot()["server_url"],expected)

    def test_snapshot_isolation(self):
        c=self.instance()
        c.update(album="A",album_id="a-album",catalogue_ready="ON")
        first=c.take_snapshot()
        self.assertFalse(c.changed.is_set())
        c.clear()
        self.assertTrue(c.changed.is_set())
        self.assertEqual(first["album_id"],"a-album")
        self.assertIsNone(c.take_snapshot()["album_id"])

    def test_closed_companion_ignores_updates(self):
        c=self.instance()
        c.close()
        c.update(album="late")
        self.assertIsNone(c.take_snapshot()["album"])

    def exercise(self,first_failure):
        c=self.instance()
        c.update(album="Old",album_id="old-album",catalogue_ready="ON")
        clients=[]
        records=[]
        class Info:
            rc=0
            def wait_for_publish(self,timeout):
                pass
            def is_published(self):
                return True
        class Client:
            def __init__(self,*args,**kwargs):
                self.index=len(clients)
                clients.append(self)
                self.up=False
                self.online=0
            def max_queued_messages_set(self,n):
                self.limit=n
            def max_inflight_messages_set(self,n):
                pass
            def will_set(self,*args,**kwargs):
                pass
            def connect(self,host,port,keepalive):
                self.host=host
            def loop_start(self):
                reject=self.index==0 and first_failure=="reject"
                self.up=not reject
                self.on_connect(self,None,None,SimpleNamespace(is_failure=reject),None)
            def subscribe(self,*args,**kwargs):
                return (0,1)
            def publish(self,topic,payload,**kwargs):
                records.append((self.index,topic,payload,kwargs))
                if topic.endswith("/availability") and payload=="online":
                    self.online+=1
                    if self.index==0 and first_failure=="disconnect":
                        self.up=False
                        self.on_disconnect(self,None,None,None,None)
                    elif self.index==1:
                        if self.online==1:
                            c.update(album="Newest",album_id="newest-album")
                            self.on_message(self,None,SimpleNamespace(topic="homeassistant/status",payload=b"online"))
                        else:
                            c.stop.set()
                return Info()
            def is_connected(self):
                return self.up
            def disconnect(self):
                self.up=False
            def loop_stop(self):
                pass
        paho=ModuleType("paho")
        mqtt=ModuleType("paho.mqtt")
        api=ModuleType("paho.mqtt.client")
        paho.mqtt=mqtt
        mqtt.client=api
        api.Client=Client
        api.CallbackAPIVersion=SimpleNamespace(VERSION2=2)
        api.MQTT_ERR_SUCCESS=0
        calls=[]
        def service(*args,**kwargs):
            calls.append(1)
            return io.BytesIO(json.dumps({"data":{"host":"broker"+str(len(calls)),"port":1883}}).encode())
        def retry_wait(seconds):
            if seconds==10 and not c.stop.is_set():
                c.update(album="Replacement",album_id="replacement-album")
                if len(calls)>=2:
                    c.stop.set()
            return c.stop.is_set()
        with patch.dict(sys.modules,{"paho":paho,"paho.mqtt":mqtt,"paho.mqtt.client":api}), \
             patch.dict("os.environ",{"SUPERVISOR_TOKEN":"test"}), \
             patch("companion.urllib.request.urlopen",side_effect=service), \
             patch.object(c.stop,"wait",side_effect=retry_wait):
            c.run()
        self.assertEqual(len(calls),2)
        self.assertEqual([cl.host for cl in clients],["broker1","broker2"])
        second=[(topic,payload,kw) for idx,topic,payload,kw in records if idx==1]
        self.assertEqual(sum(topic.endswith("/config") for topic,_,_ in second),2*len(FIELDS))
        configs=[json.loads(payload) for topic,payload,_ in second if topic.endswith("/server_url/config")]
        self.assertEqual(len(configs),2)
        for cfg in configs:
            self.assertEqual(cfg["entity_category"],"diagnostic")
            self.assertEqual(cfg["name"],"OpenSubsonic server URL")
            self.assertEqual(cfg["value_template"],"{{ value_json.server_url }}")
        states=[json.loads(payload) for topic,payload,_ in second if topic.endswith("/state")]
        self.assertTrue(all(s["server_url"]==c.state["server_url"] for s in states))
        self.assertEqual([s["album_id"] for s in states],["replacement-album","newest-album"])
        self.assertEqual(second[0][1],"offline")
        self.assertEqual(second[-1][1],"offline")
        for index,(topic,payload,kw) in enumerate(second):
            self.assertEqual(kw,{"qos":1,"retain":True})
            if topic.endswith("/availability") and payload=="online":
                self.assertTrue(second[index-1][0].endswith("/state"))

    def test_rejected_connection_refreshes_service(self):
        self.exercise("reject")

    def test_disconnect_refreshes_service_and_birth_snapshot(self):
        self.exercise("disconnect")

if __name__=="__main__":
    unittest.main()
