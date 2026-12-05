"""Offline artwork structure and bounded response tests."""
import io
import struct
import sys
import threading
import time
import unittest
import zlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from artwork import mime
from metadata_diagnostic import read_bounded

def chunk(kind,payload):
    return struct.pack(">I",len(payload))+kind+payload+struct.pack(">I",zlib.crc32(kind+payload))

def png(width=1):
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",width,1,8,2,0,0,0))
            +chunk(b"IDAT",zlib.compress(b"\0\0\0\0"))+chunk(b"IEND",b""))

class RobustnessTests(unittest.TestCase):
    def test_png_structure(self):
        self.assertEqual(mime(png()),"image/png")
        self.assertIsNone(mime(png(100000)))
        self.assertIsNone(mime(png()[:-1]))
        bad=bytearray(png())
        bad[29]^=1
        self.assertIsNone(mime(bytes(bad)))

    def test_invalid_jpeg(self):
        self.assertIsNone(mime(b"\xff\xd8\xffgarbage\xff\xd9"))

    def test_bounded_read(self):
        self.assertEqual(read_bounded(io.BytesIO(b"abcd"),4),b"abcd")
        with self.assertRaises(ValueError):
            read_bounded(io.BytesIO(b"abcde"),4)

    def test_cancel_during_read(self):
        cancel=threading.Event()
        class Response:
            def read1(self,n):
                cancel.set()
                return b"x"
        with self.assertRaises(TimeoutError):
            read_bounded(Response(),10,cancel,time.monotonic()+10)

    def test_expired_deadline(self):
        with self.assertRaises(TimeoutError):
            read_bounded(io.BytesIO(b"abc"),10,deadline=time.monotonic()-1)

if __name__=="__main__":
    unittest.main()
