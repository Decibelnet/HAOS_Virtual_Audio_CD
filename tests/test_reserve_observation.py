import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from webdav import ReserveObservation, StreamInference

class ReserveTests(unittest.TestCase):
    def test_header_and_decay(self):
        r=ReserveObservation(17696)
        r.delivered(0,100,1)
        self.assertIsNone(r.first_pcm)
        r.delivered(100,17596+176400*20,2)
        self.assertEqual(r.estimate(2),(20.,0.,19.,"healthy"))
        self.assertEqual(r.estimate(7),(20.,5.,14.,"build"))
        self.assertEqual(r.estimate(14),(20.,12.,7.,"recovery"))
        self.assertEqual(r.estimate(30),(20.,28.,0.,"recovery"))
    def test_distant_range_excludes_prior_audio(self):
        r=ReserveObservation(17696)
        r.delivered(17696+314*176400,176400,4)
        self.assertEqual(r.estimate(4),(1.,0.,0.,"recovery"))
    def test_handover_and_cleanup(self):
        i=StreamInference()
        h=17696
        size=h+463*176400
        def begin(offset,now,client="ma",session="disc"):
            return i.begin(session,30225,client,offset,size-1,size,h,now)[0]
        old=begin(h,0)
        probe=begin(0,8)
        i.finish(probe)
        a=begin(h+318*176400,9)
        i.delivered(a,h+318*176400,176400*20,10)
        self.assertEqual(i.snapshot(10),[(a,(20.,0.,19.,"healthy"))])
        probe=begin(0,12)
        i.finish(probe)
        b=begin(h+257*176400,13)
        self.assertEqual(i.snapshot(14),[(b,(0.,0.,0.,"recovery"))])
        self.assertFalse(i.finish(a))
        self.assertTrue(i.finish(b))
        self.assertEqual(i.snapshot(15),[])
        self.assertFalse(i.finish(old))
        self.assertEqual(i.reserves,{})
        self.assertEqual(i.active,{})
    def test_client_and_session_isolation(self):
        i=StreamInference()
        h=17696
        size=h+463*176400
        for client,session in (("a","disc"),("b","disc"),("a","other")):
            i.begin(session,30225,client,h,size-1,size,h,0)
            i.begin(session,30225,client,h+300*176400,size-1,size,h,1)
        self.assertEqual(len(i.snapshot(2)),3)

if __name__=="__main__":
    unittest.main()
