"""Offline ownership and profile tests; real GStreamer needs an optical drive."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from app import VerifiedDrive,GSTREAMER_PROFILES

class VerifiedDriveTests(unittest.TestCase):
    def test_profiles_and_lazy_ownership(self):
        for mode,profile in (("balanced",6),("secure",255)):
            toc=Mock(tracks=[(1,0,150),(2,150,300)])
            with patch("app.Drive",return_value=toc),patch("app.Balanced") as backend:
                d=VerifiedDrive("/dev/sr0",mode)
                toc.close.assert_called_once()
                backend.assert_not_called()
                backend.return_value.sectors.return_value=b"x"*2352
                self.assertEqual(d.sectors(150,1),b"x"*2352)
                backend.assert_called_once_with("/dev/sr0",0,profile,-1)
                d.sectors(151,1)
                backend.assert_called_once()
                d.close()
                d.close()
                backend.return_value.close.assert_called_once()

    def test_explicit_cache_model_forwarded_to_lazy_backend(self):
        for mode,profile in (("balanced",6),("secure",255)):
            for cache in (300,600,900,1200):
                with self.subTest(mode=mode,cache=cache):
                    toc=Mock(tracks=[(1,32,150)])
                    with patch("app.Drive",return_value=toc),patch("app.Balanced") as backend:
                        d=VerifiedDrive("/dev/sr0",mode,cache)
                        toc.close.assert_called_once()
                        backend.assert_not_called()
                        try:
                            d.sectors(32,1)
                            backend.assert_called_once_with("/dev/sr0",32,profile,cache)
                        finally:
                            d.close()
                        backend.return_value.close.assert_called_once()

    def test_noncontiguous_toc_rejected(self):
        toc=Mock(tracks=[(1,0,150),(3,300,450)])
        with patch("app.Drive",return_value=toc),patch("app.Balanced") as backend:
            with self.assertRaises(OSError):
                VerifiedDrive("/dev/sr0","secure")
            toc.close.assert_called_once()
            backend.assert_not_called()

    def test_failed_initialization_does_not_retain_reader(self):
        toc=Mock(tracks=[(1,0,150)])
        with patch("app.Drive",return_value=toc),patch("app.Balanced",side_effect=OSError("preroll")):
            d=VerifiedDrive("/dev/sr0","balanced")
            with self.assertRaises(OSError):
                d.sectors(0,1)
            self.assertIsNone(d.reader)
            d.close()

if __name__=="__main__":
    unittest.main()
