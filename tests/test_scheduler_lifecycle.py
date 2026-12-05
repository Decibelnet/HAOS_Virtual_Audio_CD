"""Deterministic tests of scheduler shutdown, queue bounds and read recovery."""
import sys
import unittest
import threading
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from scheduler import ScheduledReader,SECTOR
from disc_session import Session

TRACKS=[(1,0,256)]

class Drive:
    tracks=TRACKS
    def __init__(self):
        self.entered=threading.Event()
        self.release=threading.Event()
        self.closed=0
        self.calls=[]
    def sectors(self,pos,count):
        self.calls.append((pos,count))
        self.entered.set()
        if not self.release.wait(5):
            raise OSError("Test backend deadline")
        return b"".join(bytes([i%256])*SECTOR for i in range(pos,pos+count))
    def close(self):
        self.closed+=1

class SchedulerTests(unittest.TestCase):
    def wait_for(self,predicate):
        deadline=time.monotonic()+2
        while not predicate():
            if time.monotonic()>=deadline:
                self.fail("Timed out waiting for test state")
            time.sleep(.005)
    def spawn(self,fn):
        result=[]
        def run():
            try:
                result.append(fn())
            except Exception as exc:
                result.append(exc)
        t=threading.Thread(target=run,daemon=True)
        t.start()
        return t,result
    def test_queue_limit_and_shutdown(self):
        d=Drive()
        s=ScheduledReader(d,TRACKS,SECTOR*256,early=True,max_pending=1)
        self.addCleanup(s.close)
        self.addCleanup(d.release.set)
        active,a=self.spawn(lambda:s.sectors(0,8))
        self.assertTrue(d.entered.wait(2))
        queued,b=self.spawn(lambda:s.sectors(160,8))
        self.wait_for(lambda:len(s.pending)==1)
        with self.assertRaisesRegex(OSError,"queue full"):
            s.sectors(200,8)
        closer,c=self.spawn(s.close)
        active.join(2)
        queued.join(2)
        self.assertFalse(active.is_alive())
        self.assertFalse(queued.is_alive())
        self.assertIsInstance(a[0],OSError)
        self.assertIsInstance(b[0],OSError)
        self.assertTrue(closer.is_alive())
        d.release.set()
        closer.join(2)
        self.assertFalse(closer.is_alive())
        self.assertEqual(c,[None])
        self.assertEqual(len(s.cache),0)
        self.assertEqual(len(d.calls),1)
        with self.assertRaises(OSError):
            s.sectors(0,1)
    def test_session_handle_survives_active_read(self):
        d=Drive()
        s=Session(d,SECTOR*256)
        self.addCleanup(s.close)
        self.addCleanup(d.release.set)
        t,result=self.spawn(lambda:s.sectors(0,8))
        self.assertTrue(d.entered.wait(2))
        closer,c=self.spawn(s.close)
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertIsInstance(result[0],OSError)
        self.assertEqual(d.closed,0)
        self.assertTrue(closer.is_alive())
        d.release.set()
        closer.join(2)
        self.assertEqual(c,[None])
        self.assertEqual(d.closed,1)
        s.close()
        self.assertEqual(d.closed,1)
    def test_exact_audio_and_cache(self):
        d=Drive()
        d.release.set()
        s=ScheduledReader(d,TRACKS,SECTOR*256,early=True)
        self.addCleanup(s.close)
        expected=b"".join(bytes([i])*SECTOR for i in range(7,24))
        self.assertEqual(s.sectors(7,17),expected)
        self.assertTrue(s.wait_idle(2))
        calls=len(d.calls)
        self.assertEqual(s.sectors(7,17),expected)
        self.assertEqual(len(d.calls),calls)
        self.assertTrue(all(n<=8 for _,n in d.calls))
    def test_read_failure_then_recovery(self):
        class Fault(Drive):
            def sectors(self,pos,count):
                if not self.calls:
                    self.calls.append((pos,count))
                    raise OSError("Simulated optical error")
                return super().sectors(pos,count)
        d=Fault()
        d.release.set()
        s=ScheduledReader(d,TRACKS,SECTOR*256,early=True)
        self.addCleanup(s.close)
        with self.assertRaises(OSError):
            s.sectors(0,8)
        self.assertEqual(s.sectors(0,8),b"".join(bytes([i])*SECTOR for i in range(8)))
        self.assertTrue(s.wait_idle(2))

if __name__=="__main__":
    unittest.main()
