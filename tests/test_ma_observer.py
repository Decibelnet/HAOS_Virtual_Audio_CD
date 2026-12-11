import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from ma_observer import Observer

def queue(track,state="playing",q="player"):
    return dict(queue_id=q,active=True,state=state,current_item=dict(media_item=dict(provider="opensubsonic--test",item_id="0123456789ab-track-"+str(track))))

class ObserverTests(unittest.TestCase):
    def test_handover_and_preload(self):
        o=Observer()
        o.ready=True
        o.queue(queue(4))
        o.begin(1,"0123456789ab-track-4","distant_same_track_seek")
        o.begin(2,"0123456789ab-track-5","audio_start")
        self.assertEqual(o.decision()[0],1)
        o.queue(queue(5))
        self.assertEqual(o.decision()[0],2)
        o.finish(1)
        self.assertEqual(o.decision()[0],2)
        o.clear()
        self.assertEqual(o.decision()[0],None)
    def test_pause_and_ambiguity(self):
        o=Observer()
        o.ready=True
        o.queue(queue(4))
        o.begin(1,"0123456789ab-track-4","audio_start")
        o.queue(queue(4,"paused"))
        self.assertIsNone(o.decision()[0])
        o.queue(queue(4))
        o.queue(queue(5,q="second"))
        self.assertIsNone(o.decision()[0])
