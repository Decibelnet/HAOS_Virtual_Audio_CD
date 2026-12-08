"""Sustained competing demand with a simulated expensive optical seek.

The restored production default must retain useful sequential windows and
avoid the seek amplification observed in dev.3. This is a scheduler model,
not a measurement of GStreamer or actual hardware throughput.
"""
import sys
import unittest
import time
from pathlib import Path
from threading import Barrier, Thread

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from disc_session import Session
from scheduler import SECTOR

def pcm(pos,count):
    return b"".join((i.to_bytes(4,"little")*(SECTOR//4)) for i in range(pos,pos+count))

class SeekBackend:
    tracks=[(1,0,4096),(2,4096,8192)]
    def __init__(self):
        self.next_pos=None
        self.seeks=0
        self.reads=0
        self.cost=0
    def sectors(self,pos,count):
        if self.next_pos!=pos:
            self.seeks+=1
            self.cost+=450  # model six seconds at 75 sectors/sec
            time.sleep(.002)
        self.reads+=count
        self.cost+=count/2.5
        self.next_pos=pos+count
        return pcm(pos,count)
    def close(self):
        pass

class SustainedTests(unittest.TestCase):
    def simulate(self,interrupt):
        backend=SeekBackend()
        session=Session(backend,SECTOR*8192,interrupt_read_ahead=interrupt)
        gate=Barrier(2,timeout=5)
        errors=[]
        def stream(start):
            try:
                for i in range(24):
                    gate.wait()
                    pos=start+i*28
                    actual=session.sectors(pos,28)
                    if actual!=pcm(pos,28):
                        raise AssertionError("wrong PCM sector")
                    gate.wait()
            except BaseException as exc:
                errors.append(exc)
                gate.abort()
        workers=[Thread(target=stream,args=(start,)) for start in (0,4096)]
        try:
            for w in workers:
                w.start()
            for w in workers:
                w.join(10)
            self.assertFalse(any(w.is_alive() for w in workers))
            self.assertFalse(errors,repr(errors))
            self.assertTrue(session.reader.wait_idle(5))
            return backend.seeks,backend.cost
        finally:
            gate.abort()
            session.close()
            for w in workers:
                w.join(5)

    def test_restored_policy_avoids_seek_amplification(self):
        restored_seeks,restored_cost=self.simulate(False)
        experimental_seeks,experimental_cost=self.simulate(True)
        self.assertLessEqual(restored_seeks,16)
        self.assertGreater(experimental_seeks,restored_seeks)
        self.assertGreater(experimental_cost,restored_cost)
        print(f"Simulated competing streams: restored seeks={restored_seeks}, experimental seeks={experimental_seeks}; cost={restored_cost:.1f}/{experimental_cost:.1f}")

    def test_production_default_is_non_interruptible(self):
        session=Session(SeekBackend(),SECTOR*512)
        try:
            self.assertFalse(session.reader.interrupt_read_ahead)
        finally:
            session.close()

if __name__=="__main__":
    unittest.main()
