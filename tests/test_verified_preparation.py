"""Verified preparation preserves sector addressing and media guards."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from dynamic_webdav import prepare_verified_session
from disc_session import Session
from scheduler import SECTOR

class PrepareTests(unittest.TestCase):
    def make_session(self):
        drive=Mock()
        drive.tracks=[(1,32,512),(2,512,1024)]
        drive.lock=Lock()
        drive.sectors.side_effect=lambda pos,count: b"".join(bytes([i%256])*SECTOR for i in range(pos,pos+count))
        session=Session(drive,SECTOR*512)
        self.addCleanup(session.close)
        return session,drive

    def test_verified_modes_warm_exact_first_window(self):
        for mode in ("balanced","secure"):
            with self.subTest(mode=mode):
                session,drive=self.make_session()
                with contextlib.redirect_stdout(io.StringIO()):
                    prepare_verified_session(session,mode,Event())
                self.assertTrue(session.reader.wait_idle())
                self.assertEqual(drive.sectors.call_args_list[0].args,(32,8))
                calls=drive.sectors.call_count
                self.assertEqual(session.sectors(32,32),b"".join(bytes([i%256])*SECTOR for i in range(32,64)))
                self.assertEqual(drive.sectors.call_count,calls)
                drive.check.assert_called_once()

    def test_fast_does_not_prepare(self):
        session,drive=self.make_session()
        prepare_verified_session(session,"fast",Event())
        drive.sectors.assert_not_called()
        drive.check.assert_not_called()

    def test_cancelled_before_read(self):
        session,drive=self.make_session()
        stopping=Event()
        stopping.set()
        with self.assertRaisesRegex(OSError,"cancelled"):
            prepare_verified_session(session,"balanced",stopping)
        drive.sectors.assert_not_called()

    def test_media_change_rejects_preparation(self):
        session,drive=self.make_session()
        drive.check.side_effect=OSError("Media changed")
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(OSError,"Media changed"):
                prepare_verified_session(session,"balanced",Event())

if __name__=="__main__":
    unittest.main()
