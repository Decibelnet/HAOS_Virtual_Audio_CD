import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from webdav import StreamInference

class StreamInferenceTests(unittest.TestCase):
    def setUp(self):
        self.i=StreamInference()
        self.header=17696
        self.size=self.header+463*176400

    def begin(self,offset=0,now=0,session="disc",track=30225,client="ma",end=None):
        return self.i.begin(session,track,client,offset,self.size-1 if end is None else end,self.size,self.header,now)

    def seek(self,**kw):
        return self.begin(offset=self.header+314*176400,**kw)

    def prepare(self):
        old=self.begin(offset=self.header)
        probe=self.begin(now=8)
        self.i.finish(probe[0])
        return old[0]

    def test_seek_and_resume(self):
        old=self.prepare()
        token,reason,offset=self.seek(now=9)
        self.assertEqual((reason,offset),("distant_same_track_seek",314))
        self.assertEqual(self.seek(now=10)[1],"no_recent_probe")
        self.i.finish(token)
        self.i.finish(old)
        self.assertFalse(any(k[0]==old for k in self.i.active.items()))

    def test_probes(self):
        self.assertEqual(self.begin()[1],"header_probe")
        self.assertEqual(self.begin(offset=self.header)[1],"audio_start")

    def test_boundaries(self):
        self.prepare()
        self.assertEqual(self.seek(now=9,end=self.header+315*176400)[1],"bounded_range")
        self.assertEqual(self.begin(offset=self.header+29*176400,now=9)[1],"short_seek")
        self.assertEqual(self.seek(now=9,track=1)[1],"no_older_stream")
        self.assertEqual(self.seek(now=9,session="new")[1],"no_older_stream")
        self.assertEqual(self.seek(now=9,client="other")[1],"no_older_stream")
        self.assertEqual(self.seek(now=24)[1],"no_recent_probe")

    def test_closed_old_request(self):
        old=self.prepare()
        self.i.finish(old)
        self.assertEqual(self.seek(now=9)[1],"no_older_stream")

    def test_recent_bound(self):
        for n in range(200):
            token,_,_=self.begin(track=n)
            self.i.finish(token)
        self.assertEqual(len(self.i.recent),128)
        self.assertEqual(len(self.i.active),0)

if __name__=="__main__":
    unittest.main()
