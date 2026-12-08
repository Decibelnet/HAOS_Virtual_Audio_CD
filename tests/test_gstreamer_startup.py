"""Offline tests of the direct PLAYING startup and subsequent accurate seeks."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from app import Balanced, SECTOR

class Pipeline:
    def __init__(self,origin):
        self.origin=origin
        self.pos=origin
        self.states=[]
        self.seeks=[]
        self.properties={}
        self.fail=False
        self.short=False
        self.fail_start=False
    def get_by_name(self,name):
        return self
    def set_property(self,key,value):
        self.properties[key]=value
    def get_property(self,key):
        return self.properties[key]
    def connect(self,*args):
        pass
    def set_state(self,state):
        self.states.append(state)
        return 0 if self.fail_start and state=="PLAYING" else 1
    def get_state(self,timeout):
        return (1,"PLAYING",None)
    def seek_simple(self,fmt,flags,target):
        self.seeks.append((fmt,flags,target))
        if self.fail:
            return False
        self.pos=self.origin+target*75//1000000000
        return True
    def emit(self,*args):
        data=bytes([self.pos%256])*SECTOR
        self.pos+=1
        if self.short:
            self.short=False
            data+=b"x"
        return types.SimpleNamespace(get_buffer=lambda:types.SimpleNamespace(get_size=lambda:len(data),extract_dup=lambda a,b:data))

class StartupTests(unittest.TestCase):
    def build(self,origin,profile=6,fail_start=False,cache=-1):
        pipe=Pipeline(origin)
        pipe.fail_start=fail_start
        launches=[]
        gst=types.SimpleNamespace(SECOND=1000000000,State=types.SimpleNamespace(PLAYING="PLAYING",NULL="NULL"),
             StateChangeReturn=types.SimpleNamespace(FAILURE=0),Format=types.SimpleNamespace(TIME="TIME"),
             SeekFlags=types.SimpleNamespace(FLUSH=1,ACCURATE=2),init=lambda _:None,
             parse_launch=lambda spec:(launches.append(spec) or pipe))
        gi=types.ModuleType("gi")
        gi.require_version=lambda *args:None
        repository=types.ModuleType("gi.repository")
        repository.Gst=gst
        with patch.dict(sys.modules,{"gi":gi,"gi.repository":repository}):
            reader=Balanced("/dev/sr0",origin,profile,cache)
        self.assertIn(f"paranoia-mode={profile}",launches[0])
        return reader,pipe

    def test_origin_then_sequential_then_accurate_seek(self):
        for origin in (0,32):
            for profile in (6,255):
                with self.subTest(origin=origin,profile=profile):
                    reader,p=self.build(origin,profile)
                    try:
                        self.assertEqual(p.states,["PLAYING"])
                        self.assertEqual(reader.sectors(origin,2),bytes([origin])*SECTOR+bytes([origin+1])*SECTOR)
                        self.assertEqual(reader.sectors(origin+2,1),bytes([origin+2])*SECTOR)
                        self.assertEqual(p.seeks,[])
                        self.assertEqual(reader.sectors(origin+150,1),bytes([(origin+150)%256])*SECTOR)
                        self.assertEqual(p.seeks,[("TIME",3,2000000000)])
                        self.assertEqual(reader.sectors(origin,1),bytes([origin])*SECTOR)
                        self.assertEqual(p.seeks[-1],("TIME",3,0))
                    finally:
                        reader.close()
                    self.assertEqual(p.states[-1],"NULL")

    def test_cache_model_preserves_default_and_profiles(self):
        for profile in (6,255):
            for cache in (-1,300,600,900,1200):
                with self.subTest(profile=profile,cache=cache):
                    reader,p=self.build(32,profile,cache=cache)
                    try:
                        if cache==-1:
                            self.assertNotIn("cache-size",p.properties)
                        else:
                            self.assertEqual(p.properties["cache-size"],cache)
                        self.assertEqual(reader.sectors(32,1),bytes([32])*SECTOR)
                        self.assertEqual(p.seeks,[])
                    finally:
                        reader.close()

    def test_initial_non_origin_is_accurately_seeked(self):
        reader,p=self.build(32)
        try:
            self.assertEqual(reader.sectors(182,1),bytes([182])*SECTOR)
            self.assertEqual(p.seeks,[("TIME",3,2000000000)])
        finally:
            reader.close()

    def test_failed_initial_read_does_not_reuse_shortcut(self):
        reader,p=self.build(32)
        try:
            p.short=True
            with self.assertRaises(OSError):
                reader.sectors(32,1)
            self.assertEqual(reader.sectors(32,1),bytes([32])*SECTOR)
            self.assertEqual(p.seeks,[("TIME",3,0)])
        finally:
            reader.close()

    def test_failed_seek_invalidates_previous_position(self):
        reader,p=self.build(0)
        try:
            reader.sectors(0,1)
            p.fail=True
            with self.assertRaises(OSError):
                reader.sectors(150,1)
            p.fail=False
            self.assertEqual(reader.sectors(1,1),bytes([1])*SECTOR)
            self.assertEqual(len(p.seeks),2)
        finally:
            reader.close()

    def test_immediate_start_failure(self):
        with self.assertRaisesRegex(OSError,"startup failed"):
            self.build(0,fail_start=True)

if __name__=="__main__":
    unittest.main()
