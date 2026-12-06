"""Offline recovery scheduling and immutable audio resource tests."""
import sys
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from metadata_recovery import Recovery
from opensubsonic import SonicCatalogue

class RecoveryTests(unittest.TestCase):
    def test_backoff_and_server_delay(self):
        r=Recovery("disc",[(1,0,150)])
        r.failed("transient retries exhausted",100)
        self.assertEqual(r.due,110)
        self.assertFalse(r.ready(109))
        self.assertTrue(r.ready(110))
        r.started()
        self.assertIsNone(r.due)
        r.failed("lookup deadline",111,200)
        self.assertEqual(r.due,200)
        for _ in range(20):
            r.failed("transient retries exhausted",200)
        self.assertEqual(r.interval,300)
        self.assertEqual(r.due,500)

    def test_terminal_results(self):
        for reason in ("no exact match","ambiguous releases","invalid metadata","HTTPError: forbidden"):
            r=Recovery("disc",[])
            r.failed(reason,100)
            self.assertIsNone(r.due)

    def test_live_refresh_preserves_audio(self):
        s=SimpleNamespace(id="abcdef123456",valid=Event(),
                          drive=SimpleNamespace(tracks=[(1,0,150)],valid=Event()))
        s.valid.set()
        s.drive.valid.set()
        track=SimpleNamespace(size=12345)
        old_cover=SimpleNamespace(size=100)
        new_cover=SimpleNamespace(size=200)
        prefix="/cd/"+s.id+"/"
        cat=SonicCatalogue()
        cat.publish(s,None,("image/jpeg",b"old"),{prefix+"Track01.wav":track,prefix+"folder.jpg":old_cover})
        before=cat.snapshot()
        tid=before[3][0]["id"]
        cat.set_starred([tid],True)
        meta={1:dict(title="New track",album="New album",artist="Artist",album_artist="Artist",date="2000",disc="1")}
        cat.publish(s,meta,("image/png",b"new"),{prefix+"Track01.wav":track,prefix+"folder.png":new_cover},refresh=True)
        after=cat.snapshot()
        self.assertEqual(after[1]["id"],s.id+"-r1-album")
        revised=after[3][0]["id"]
        self.assertEqual(revised,s.id+"-r1-track-1")
        self.assertNotEqual(revised,tid)
        self.assertIs(after[4][revised],before[4][tid])
        self.assertEqual(after[3][0]["size"],before[3][0]["size"])
        self.assertIs(after[4][tid],before[4][tid])
        self.assertIn("starred",after[3][0])
        self.assertEqual(after[1]["name"],"New album")
        self.assertNotEqual(before[1]["coverArt"],after[1]["coverArt"])
        self.assertIs(after[4][after[1]["coverArt"]],new_cover)
        self.assertIs(after[4][before[1]["coverArt"]],new_cover)
        with self.assertRaises(ValueError):
            cat.publish(s,meta,None,{prefix+"Track01.wav":track},refresh=True)
        s.valid.clear()
        with self.assertRaises(ValueError):
            cat.publish(s,meta,None,{prefix+"Track01.wav":track},refresh=True)
        cat.clear()
        self.assertIsNone(cat.snapshot())

if __name__=="__main__":
    unittest.main()
