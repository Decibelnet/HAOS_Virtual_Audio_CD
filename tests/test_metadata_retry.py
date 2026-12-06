"""Deterministic offline metadata retry and cancellation tests."""
import sys
import unittest
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
import metadata_cache as cache
from companion import metadata_status

DISC="Xi8v0fBOHAUQiRdN0hIOWqks0Wk-"
TOC=[(1,0,150)]
META={1:dict(title="Track",artist="Artist",album="Album",album_artist="Artist",
             date="2003",track="1/1",disc="1",release_id="12345678-1234-1234-1234-123456789abc")}

class Clock:
    def __init__(self):
        self.now=100.0
        self.cancelled=False
    def monotonic(self):
        return self.now
    def wait(self,seconds):
        self.now+=seconds
        return self.cancelled
    def is_set(self):
        return self.cancelled

class RetryTests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name,value in (("ROOT",Path(self.tmp.name)),("last_request",0.0),("not_before",0.0)):
            p=patch.object(cache,name,value)
            p.start()
            self.addCleanup(p.stop)
        p=patch.object(cache.time,"monotonic",self.clock.monotonic)
        p.start()
        self.addCleanup(p.stop)

    def resolve(self,seconds=18):
        return cache.resolve(DISC,TOC,self.clock,self.clock.now+seconds)

    def test_http_503_then_success(self):
        error=urllib.error.HTTPError("https://musicbrainz.org",503,"Unavailable",{},None)
        with patch.object(cache,"lookup_exact",side_effect=[error,(META,"unique exact match")]) as lookup:
            self.assertEqual(self.resolve()[0],META)
            self.assertEqual(lookup.call_count,2)
        self.assertEqual(cache.load(DISC,TOC),META)

    def test_exhausted_service(self):
        with patch.object(cache,"lookup_exact",side_effect=urllib.error.URLError("offline")) as lookup:
            meta,reason=self.resolve()
            self.assertIsNone(meta)
            self.assertEqual(lookup.call_count,3)
            self.assertEqual(metadata_status(meta,reason),"service_unavailable")
        self.assertIsNone(cache.load(DISC,TOC))

    def test_retry_after_beyond_deadline(self):
        error=urllib.error.HTTPError("https://musicbrainz.org",429,"Limit",{"Retry-After":"60"},None)
        with patch.object(cache,"lookup_exact",side_effect=error) as lookup:
            meta,reason=self.resolve()
            self.assertIsNone(meta)
            self.assertEqual(lookup.call_count,1)
            self.assertEqual(metadata_status(meta,reason),"service_unavailable")

    def test_cancel_before_request(self):
        self.clock.cancelled=True
        with patch.object(cache,"lookup_exact") as lookup:
            self.assertIsNone(self.resolve()[0])
            lookup.assert_not_called()

    def test_cancel_during_retry(self):
        def fail(*args,**kwargs):
            self.clock.cancelled=True
            raise urllib.error.URLError("offline")
        with patch.object(cache,"lookup_exact",side_effect=fail) as lookup:
            self.assertIsNone(self.resolve()[0])
            self.assertEqual(lookup.call_count,1)

    def test_background_single_attempt_respects_retry_after(self):
        error=urllib.error.HTTPError("https://musicbrainz.org",429,"Limit",{"Retry-After":"60"},None)
        with patch.object(cache,"lookup_exact",side_effect=error) as lookup:
            meta,reason=cache.resolve(DISC,TOC,self.clock,self.clock.now+10,attempts=1)
            self.assertIsNone(meta)
            self.assertEqual(lookup.call_count,1)
            self.assertEqual(cache.not_before,160)
            self.assertEqual(metadata_status(meta,reason),"service_unavailable")
            meta,reason=cache.resolve(DISC,TOC,self.clock,self.clock.now+10,attempts=1)
            self.assertEqual(lookup.call_count,1)

    def test_cache_without_network(self):
        cache.save(DISC,TOC,META)
        with patch.object(cache,"lookup_exact") as lookup:
            self.assertEqual(self.resolve(),(META,"cache hit"))
            lookup.assert_not_called()

    def test_no_match_not_cached(self):
        with patch.object(cache,"lookup_exact",return_value=(None,"no exact match")):
            self.assertEqual(self.resolve(),(None,"no exact match"))
        self.assertIsNone(cache.load(DISC,TOC))

    def test_invalid_remote_metadata(self):
        bad={1:dict(META[1],disc="not a number")}
        with patch.object(cache,"lookup_exact",return_value=(bad,"unique exact match")):
            self.assertEqual(self.resolve(),(None,"invalid metadata"))
        self.assertIsNone(cache.load(DISC,TOC))

    def test_late_success_not_cached(self):
        def late(*args,**kwargs):
            self.clock.now+=30
            return META,"unique exact match"
        with patch.object(cache,"lookup_exact",side_effect=late):
            self.assertIsNone(self.resolve()[0])
        self.assertIsNone(cache.load(DISC,TOC))

    def test_nonfinite_retry_after(self):
        for value in ("inf","nan","-inf"):
            error=urllib.error.HTTPError("https://musicbrainz.org",429,"Limit",{"Retry-After":value},None)
            self.assertEqual(cache.retry_after(error),0)

    def test_corrupt_cache(self):
        import json
        cache.cache_path(DISC).write_text(json.dumps(dict(version=1,disc_id=DISC,toc=TOC,tracks={1:dict(META[1],title="x"*4097)})))
        self.assertIsNone(cache.load(DISC,TOC))

    def test_toc_mismatch(self):
        cache.save(DISC,TOC,META)
        self.assertIsNone(cache.load(DISC,[(1,0,151)]))

if __name__=="__main__":
    unittest.main()
