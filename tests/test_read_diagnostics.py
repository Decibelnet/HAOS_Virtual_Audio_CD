"""Offline diagnostics tests; use a deterministic fake optical backend."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
import read_diagnostics as diag
from scheduler import ScheduledReader, SECTOR
from production_config import validate_options

class DiagnosticTests(unittest.TestCase):
    def tearDown(self):
        diag.configure(False)

    def test_option(self):
        self.assertFalse(validate_options({"sonic_password":"test"})["read_diagnostics"])
        self.assertTrue(validate_options({"sonic_password":"test","read_diagnostics":True})["read_diagnostics"])
        with self.assertRaisesRegex(ValueError,"read_diagnostics"):
            validate_options({"sonic_password":"test","read_diagnostics":"true"})

    def test_disabled(self):
        diag.configure(False)
        diag.observe("queue_wait", 1)
        diag.stream_started()
        diag.stream_ended()
        self.assertEqual(diag.snapshot(), ({},0,0))

    def test_aggregation(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            diag.configure(True)
            diag.observe("backend_read", 2, 150)
            diag.observe("backend_read", 1, 75)
            diag.observe("queue_depth", 3)
            diag.stream_started()
            diag.stream_started()
            diag.stream_ended()
            diag.report(force=True)
            diag.stream_ended()
        stats,active,peak=diag.snapshot()
        self.assertEqual(stats["backend_read"], (2,3,2,225))
        self.assertEqual((active,peak),(0,2))
        self.assertIn("backend_sectors_per_s=75.0",out.getvalue())
        self.assertIn("max_pending=3",out.getvalue())

    def test_scheduler_observes_without_changing_audio(self):
        class Backend:
            def sectors(self,pos,count):
                return b"".join(bytes([i%256])*SECTOR for i in range(pos,pos+count))
        backend=Backend()
        with contextlib.redirect_stdout(io.StringIO()):
            diag.configure(True)
            reader=ScheduledReader(backend,[(1,0,1024)],SECTOR*512,early=True)
            try:
                self.assertEqual(reader.sectors(0,32),backend.sectors(0,32))
                self.assertTrue(reader.wait_idle())
                self.assertEqual(reader.sectors(0,32),backend.sectors(0,32))
                stats,_,_=diag.snapshot()
                self.assertEqual(stats["cache_miss"][3],32)
                self.assertEqual(stats["cache_hit"][3],32)
                self.assertEqual(stats["backend_read"][3],128)
                self.assertEqual(stats["queue_wait"][0],1)
                self.assertEqual(stats["request_wait"][0],1)
            finally:
                reader.close()

if __name__=="__main__":
    unittest.main()
