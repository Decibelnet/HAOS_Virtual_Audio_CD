"""Exercise actual dynamic catalogue loop with simulated media and delayed lookup."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from types import SimpleNamespace
from threading import Event
from queue import Queue

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
import dynamic_webdav as dyn
from app import VirtualWav

class LifecycleTests(unittest.TestCase):
    def test_retired_result_cannot_publish_into_replacement(self):
        # The real loop runs through A, empty tray, B, then receives A's
        # delayed result while B's lookup is pending, followed by B's result.
        state={"step":0}
        published=[]
        sessions=[]
        results=Queue()
        workers=[]
        class FakeThread:
            def __init__(self,target,args=(),**kwargs):
                self.target=target
                self.args=args
                self.alive=False
            def start(self):
                if self.args:
                    workers.append(self)
                    self.alive=True
            def is_alive(self):
                return self.alive
            def join(self):
                pass
        class Stop:
            def is_set(self):
                return state["step"]>=4
            def set(self):
                state["step"]=4
            def wait(self,seconds):
                state["step"]+=1
                if state["step"]==2:
                    workers[0].alive=False
                if state["step"]==3:
                    self_test.assertTrue(workers[0].args[3].is_set())
                    results.put(("a",meta("A"),"unique exact match",None,True))
                    results.put(("b",meta("B"),"unique exact match",None,True))
                return self.is_set()
        def meta(name):
            return {1:dict(title=name,artist="Artist",album=name,album_artist="Artist",date="",track="1/1",disc="1")}
        def session(drive,capacity,adaptive=False):
            self_test.assertFalse(adaptive)  # default Fast session
            s=SimpleNamespace(id="a" if not sessions else "b",drive=drive,valid=Event(),
                              reader=SimpleNamespace(cache={},worker=SimpleNamespace(is_alive=lambda:False)),
                              close=drive.close)
            s.valid.set()
            sessions.append(s)
            return s
        def ioctl(fd,request,arg):
            if request==dyn.CDROM_DRIVE_STATUS:
                return (4,2,4,4)[state["step"]]
            return 0
        def event_factory():
            # Only the first Event is the loop's stop signal.
            if not state.get("stop_created"):
                state["stop_created"]=True
                return Stop()
            return Event()
        self_test=self
        server=Mock()
        sonic=Mock()
        sonic.publish.side_effect=lambda s,m,a,f:published.append((s.id,m))
        drive=lambda device:SimpleNamespace(tracks=[(1,0,150)],close=lambda:None)
        wav=VirtualWav
        with patch.object(dyn,"Event",side_effect=event_factory), \
             patch.object(dyn,"Thread",FakeThread), \
             patch.object(dyn,"Queue",return_value=results), \
             patch.object(dyn,"Session",side_effect=session), \
             patch.object(dyn.signal,"signal"), \
             patch.object(dyn.os,"open",return_value=7), \
             patch.object(dyn.os,"close"), \
             patch.object(dyn.os,"stat",return_value=SimpleNamespace(st_rdev=1)), \
             patch.object(dyn.os,"fstat",return_value=SimpleNamespace(st_rdev=1)), \
             patch.object(dyn.fcntl,"ioctl",side_effect=ioctl), \
             patch("drive_discovery.select",return_value="/dev/sr0"), \
             patch("metadata_diagnostic.identify",return_value=("disc",1,1,300,[150])), \
             patch("opensubsonic.SonicCatalogue",return_value=sonic), \
             patch("opensubsonic.server",return_value=server):
            dyn.run("/dev/sr0",drive,wav,1024,auto_metadata=True,protocol="opensubsonic")
        self.assertEqual(published,[("b",meta("B"))])
        self.assertEqual(len(sessions),2)
        self.assertFalse(sessions[0].valid.is_set())
        self.assertEqual(sonic.clear.call_count,2)

if __name__=="__main__":
    unittest.main()
