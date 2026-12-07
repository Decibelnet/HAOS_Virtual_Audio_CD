"""Deterministic contention tests for interruptible speculative read-ahead."""
import sys
import unittest
import time
from pathlib import Path
from threading import Event, Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from scheduler import ScheduledReader, SECTOR

def pcm(pos,count):
    return b"".join(bytes([i%256])*SECTOR for i in range(pos,pos+count))

class YieldTests(unittest.TestCase):
    def exercise(self, interrupt, second, expected_next):
        entered=Event()
        release=Event()
        calls=[]
        results={}
        errors=[]
        class Backend:
            def sectors(self,pos,count):
                calls.append((pos,count))
                if len(calls)==1:
                    entered.set()
                    if not release.wait(5):
                        raise OSError("test release timeout")
                return pcm(pos,count)
        reader=ScheduledReader(Backend(),[(1,0,512)],SECTOR*512,early=True,interrupt_read_ahead=interrupt)
        def request(key,pos,count):
            try:
                results[key]=reader.sectors(pos,count)
            except Exception as exc:
                errors.append(exc)
        a=Thread(target=request,args=("a",0,10))
        b=Thread(target=request,args=("b",second,8))
        try:
            a.start()
            self.assertTrue(entered.wait(3))
            b.start()
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                with reader.cv:
                    if reader.pending:
                        break
                time.sleep(.001)
            else:
                self.fail("second request did not queue")
            release.set()
            a.join(5)
            b.join(5)
            self.assertFalse(a.is_alive() or b.is_alive())
            self.assertFalse(errors)
            self.assertTrue(reader.wait_idle(5))
            self.assertEqual(results,{"a":pcm(0,10),"b":pcm(second,8)})
            self.assertEqual(calls[:len(expected_next)],expected_next)
            self.assertEqual(reader.sectors(0,10),pcm(0,10))
        finally:
            release.set()
            reader.close()
            a.join(5)
            if b.ident is not None:
                b.join(5)

    def test_distant_request_yields_after_demand(self):
        self.exercise(True,256,[(0,8),(8,2),(256,8)])

    def test_nearby_request_preserves_sequential_fill(self):
        self.exercise(True,32,[(0,8),(8,2),(10,8),(18,8),(26,8)])

    def test_fast_retains_original_batch(self):
        self.exercise(False,256,[(i,8) for i in range(0,128,8)]+[(256,8)])

if __name__=="__main__":
    unittest.main()
