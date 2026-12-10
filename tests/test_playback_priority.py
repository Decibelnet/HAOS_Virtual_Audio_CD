import sys
import time
import unittest
from pathlib import Path
from collections import deque
from threading import Event
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from scheduler import ScheduledReader
from webdav import StreamInference

class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.i=StreamInference()
        self.h=44
        self.size=44+463*176400
        self.old=self.begin(0)
        self.a=self.begin(300)
        self.s=ScheduledReader.__new__(ScheduledReader)
        self.s.adaptive=True
        self.s.priority_owner=None
        self.s.priority_credit=0
        self.s.cache={}
    def begin(self, offset, client="ma"):
        return self.i.begin("disc",0,client,self.h+offset*176400,self.size-1,self.size,self.h,time.monotonic(),True)[0]
    def req(self, token,pos,age=0):
        return dict(identity=(self.i,token) if token is not None else None,pos=pos,count=28,end=34725,queued=time.monotonic()-age,done=Event())
    def choose(self,*reqs):
        self.s.pending=deque(reqs)
        return self.s.dispatch()[0]
    def test_preference_and_age(self):
        b=self.req(self.old,0)
        p=self.req(self.a,22500)
        self.assertIs(self.choose(b,p),p)
        self.assertEqual(self.choose(self.req(self.old,0,21),p)["identity"][1],self.old)
    def test_quota(self):
        b=self.req(self.old,0)
        p=self.req(self.a,22500)
        for _ in range(16):
            self.assertIs(self.choose(b,p),p)
        self.assertIs(self.choose(b,p),b)
    def test_handover(self):
        self.begin(0)
        c=self.begin(250)
        b=self.req(self.old,0)
        p=self.req(self.a,22500)
        latest=self.req(c,18750)
        self.assertIs(self.choose(b,p,latest),latest)
        self.i.finish(c)
        self.assertIs(self.choose(b,p),b)
    def test_unrelated_fifo(self):
        b=self.req(None,0)
        p=self.req(self.a,22500)
        self.assertIs(self.choose(b,p),b)
    def test_deadline(self):
        p=self.req(self.a,22500)
        b=self.req(self.old,0)
        self.assertEqual(self.s.priority_deadline(p,b),20.)
        self.i.delivered(self.a,self.h+300*176400,30*176400,time.monotonic())
        self.assertEqual(self.s.priority_deadline(p,b),10.)
        self.i.finish(self.a)
        self.assertEqual(self.s.priority_deadline(p,b),5.)
if __name__=="__main__":
    unittest.main()
