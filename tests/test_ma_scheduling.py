import sys
import time
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
import ma_observer
from webdav import StreamInference

class MASchedulingTests(unittest.TestCase):
    def setUp(self):
        self.o=ma_observer.Observer(scheduling=True)
        self.o.ready=True
        ma_observer.observer=self.o
        self.r=StreamInference()
    def tearDown(self):
        ma_observer.observer=None
    def intent(self,n,state="playing",q="player"):
        self.o.queue(dict(queue_id=q,active=True,state=state,current_item=dict(media_item=dict(provider="opensubsonic--test",item_id=f"0123456789ab-track-{n}"))))
    def begin(self,n,start=44,client="ma"):
        t,reason,_=self.r.begin("disc",n,client,start,9999999,10000000,44,time.monotonic(),True)
        self.o.begin(t,f"0123456789ab-track-{n}",reason)
        return t
    def state(self,t):
        return self.r.scheduling_state(t,time.monotonic())
    def test_handover(self):
        self.intent(4)
        a=self.begin(4)
        p=self.begin(5,0)
        self.assertEqual(self.state(p)[1],a)
        self.intent(5)
        self.assertEqual(self.state(a)[1],p)
        b=self.begin(5)
        self.assertEqual(self.state(a)[1],b)
        self.o.finish(p)
        self.r.finish(p)
        self.assertEqual(self.state(a)[1],b)
        self.intent(5,"paused")
        self.assertIsNone(self.state(a))
    def test_probe_expiry(self):
        self.intent(5)
        p=self.begin(5,0)
        self.o.probe_started[p]-=16
        self.assertIsNone(self.state(p))
    def test_fallback(self):
        self.intent(4)
        a=self.begin(4)
        b=self.begin(4,6000000)
        self.assertEqual(self.state(a)[1],b)
        self.o.clear()
        self.assertEqual(self.state(a)[1],b)
        self.o.ready=True
        self.intent(4)
        self.intent(5,q="other")
        self.assertEqual(self.state(a)[1],b)
    def test_client_ambiguity(self):
        self.intent(4)
        a=self.begin(4)
        self.begin(5,client="other")
        self.assertIsNone(self.state(a))
