"""Regression tests for the verified adaptive scheduler."""
import sys
import unittest
from pathlib import Path
from threading import Event, Thread
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from scheduler import ScheduledReader, SECTOR, stream_disconnect_check

def pcm(pos,count):
    return b"".join(i.to_bytes(4,"little")*(SECTOR//4) for i in range(pos,pos+count))

class Backend:
    tracks=[(1,0,4096),(2,4096,8192)]
    def __init__(self):
        self.reads=[]
        self.entered=Event()
        self.release=Event()
        self.block=None
    def sectors(self,pos,count):
        self.reads.append((pos,count))
        if pos==self.block:
            self.entered.set()
            if not self.release.wait(5): raise RuntimeError("test gate timeout")
        return pcm(pos,count)

class AdaptiveTests(unittest.TestCase):
    def make(self,adaptive=True,capacity=2048):
        b=Backend()
        r=ScheduledReader(b,b.tracks,capacity*SECTOR,early=True,adaptive=adaptive)
        self.addCleanup(r.close)
        self.addCleanup(b.release.set)
        return b,r

    def read(self,r,pos,count=28):
        self.assertEqual(r.sectors(pos,count),pcm(pos,count))
        self.assertTrue(r.wait_idle(5))

    def test_cross_track_expansion(self):
        b,r=self.make()
        self.read(r,0)
        self.read(r,4096)
        self.read(r,256)
        self.assertIn(767,r.cache)
        self.assertLessEqual(r.peak,r.capacity)

    def test_same_track_distant_expansion(self):
        b,r=self.make()
        for pos in (0,2048,256): self.read(r,pos)
        self.assertIn(767,r.cache)
        self.assertLessEqual(r.peak,r.capacity)

    def test_single_seek_and_nearby_requests(self):
        b,r=self.make()
        for pos in (0,2048,2176,2304): self.read(r,pos)
        self.assertNotIn(2432,r.cache)
        self.assertEqual(r.contention,0)

    def test_distance_boundary(self):
        b,r=self.make()
        for pos in (0,512,1024): self.read(r,pos)
        self.assertEqual(r.contention,0)
        self.assertNotIn(1152,r.cache)

    def test_context_deadline(self):
        # Gate physical I/O at the base-window boundary and age the
        # pending request under the scheduler lock, avoiding real sleeps.
        for pending_pos,expected in ((1024,True),(5120,False)):
            with self.subTest(pending_pos=pending_pos):
                b,r=self.make()
                self.read(r,0)
                self.read(r,4096)
                b.block=376
                self.assertEqual(r.sectors(256,28),pcm(256,28))
                self.assertTrue(b.entered.wait(5))
                result=[]
                t=Thread(target=lambda:result.append(r.sectors(pending_pos,28)),daemon=True)
                t.start()
                deadline=time.monotonic()+2
                with r.cv:
                    while not r.pending and time.monotonic()<deadline:
                        r.cv.wait(.01)
                    self.assertTrue(r.pending)
                    r.pending[0]["queued"]=time.monotonic()-4
                b.release.set()
                t.join(5)
                self.assertFalse(t.is_alive())
                self.assertEqual(result,[pcm(pending_pos,28)])
                self.assertTrue(r.wait_idle(5))
                self.assertEqual(384 in r.cache,expected)

    def test_default_fifo_unchanged(self):
        b,r=self.make(False)
        for pos in (0,4096,256):self.read(r,pos)
        self.assertIn(383,r.cache)
        self.assertNotIn(384,r.cache)

    def test_small_cache_bound(self):
        b,r=self.make(capacity=256)
        for pos in (0,4096,256):self.read(r,pos)
        self.assertLessEqual(r.peak,256)
        self.assertNotIn(384,r.cache)

    def test_cancel_after_demand(self):
        b,r=self.make()
        self.read(r,0)
        self.read(r,4096)
        b.block=304
        gone=Event()
        with stream_disconnect_check(gone.is_set):
            self.assertEqual(r.sectors(256,28),pcm(256,28))
        self.assertTrue(b.entered.wait(5))
        gone.set()
        b.release.set()
        self.assertTrue(r.wait_idle(5))
        self.assertIn(311,r.cache)
        self.assertNotIn(312,r.cache)
        self.assertEqual(r.contention,0)
        self.assertIsNone(r.last_track)
        self.assertIsNone(r.last_pos)
        self.read(r,4352)
        self.assertNotIn(4480,r.cache)

    def test_probe_failure_preserves_read(self):
        b,r=self.make()
        self.read(r,0)
        self.read(r,4096)
        b.block=304
        gone=Event()
        def check():
            if gone.is_set():raise ValueError("closed socket")
            return False
        with stream_disconnect_check(check):
            self.assertEqual(r.sectors(256,28),pcm(256,28))
        self.assertTrue(b.entered.wait(5))
        gone.set()
        b.release.set()
        self.assertTrue(r.wait_idle(5))
        self.assertIn(767,r.cache)

if __name__=="__main__":
    unittest.main()
