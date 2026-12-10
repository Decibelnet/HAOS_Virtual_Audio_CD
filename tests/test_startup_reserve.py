import sys
import unittest
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from dynamic_webdav import prepare_verified_session

class StartupReserveTests(unittest.TestCase):
    def exercise(self, mode, capacity=1024, length=1000, cancelled=False):
        calls=[]
        valid=Event()
        valid.set()
        stopping=Event()
        if cancelled:
            stopping.set()
        drive=SimpleNamespace(tracks=[(1,150,150+length)],lock=Lock(),check=lambda:None)
        session=SimpleNamespace(id="test",drive=drive,reader=SimpleNamespace(capacity=capacity,batch=128),valid=valid,sectors=lambda p,n:calls.append((p,n)))
        if cancelled and mode!="fast":
            with self.assertRaises(OSError):
                prepare_verified_session(session,mode,stopping)
        else:
            prepare_verified_session(session,mode,stopping)
        return calls

    def test_verified_modes(self):
        for mode in ("balanced","secure"):
            self.assertEqual(self.exercise(mode),[(150,512)])

    def test_bounded_capacity_and_track(self):
        self.assertEqual(self.exercise("balanced",capacity=445),[(150,445)])
        self.assertEqual(self.exercise("secure",length=250),[(150,250)])

    def test_fast_and_cancel(self):
        self.assertEqual(self.exercise("fast"),[])
        self.assertEqual(self.exercise("balanced",cancelled=True),[])

if __name__=="__main__":
    unittest.main()
