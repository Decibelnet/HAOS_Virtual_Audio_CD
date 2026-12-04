"""Offline regression tests for exact MusicBrainz candidate selection."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from metadata_diagnostic import select_exact

DISC="Xi8v0fBOHAUQiRdN0hIOWqks0Wk-"
TOC=[(1,0,15360),(2,15360,30767)]

def candidate(rid,country="GB",front=True):
    artist=[{"name":"Artist"}]
    return {"id":rid,"title":"Album","country":country,"status":"Official",
            "date":"2003","artist-credit":artist,"cover-art-archive":{"front":front},
            "media":[{"position":1,"discs":[{"id":DISC}],"tracks":[
                {"position":n,"title":f"Track {n}","length":round((e-s)*1000/75),
                 "artist-credit":artist} for n,s,e in TOC]}]}

class SelectionTests(unittest.TestCase):
    def select(self,*releases):
        return select_exact({"releases":list(releases)},DISC,TOC)

    def test_unique(self):
        meta,reason=self.select(candidate("a"))
        self.assertEqual(meta[1]["release_id"],"a")

    def test_equivalent_preference_and_order(self):
        a,b,c=candidate("a","US"),candidate("b","GB"),candidate("c","GB",False)
        for rows in ((a,b,c),(c,b,a)):
            meta,reason=self.select(*rows)
            self.assertEqual(meta[1]["release_id"],"b")
            self.assertIn("3 equivalent",reason)

    def test_conflicting_titles(self):
        a,b=candidate("a"),candidate("b")
        b["media"][0]["tracks"][0]["title"]="Different"
        self.assertIsNone(self.select(a,b)[0])

    def test_normalization(self):
        a,b=candidate("a"),candidate("b")
        b["title"]="  ALBUM "
        self.assertIsNotNone(self.select(a,b)[0])

    def test_invalid_duration_filtered(self):
        a,b=candidate("a"),candidate("b")
        b["media"][0]["tracks"][0]["length"]+=3000
        self.assertEqual(self.select(a,b)[0][1]["release_id"],"a")

    def test_missing_duration_ambiguous(self):
        a,b=candidate("a"),candidate("b")
        del b["media"][0]["tracks"][0]["length"]
        self.assertIsNone(self.select(a,b)[0])

    def test_wrong_disc_id(self):
        a=candidate("a")
        a["media"][0]["discs"][0]["id"]="wrong"
        self.assertIsNone(self.select(a)[0])

    def test_no_match(self):
        self.assertIsNone(self.select()[0])

    def with_recordings(self,rid):
        release=candidate(rid)
        for i,track in enumerate(release["media"][0]["tracks"],1):
            track["recording"]={"id":f"00000000-0000-4000-8000-{i:012d}"}
        return release

    def test_same_recordings_different_track_titles(self):
        a,b=self.with_recordings("a"),self.with_recordings("b")
        b["media"][0]["tracks"][0]["title"]="Different punctuation!"
        meta,reason=self.select(a,b)
        self.assertEqual(meta[1]["release_id"],"a")
        self.assertIn("recording MBIDs",reason)

    def test_conflicting_recordings_same_text(self):
        a,b=self.with_recordings("a"),self.with_recordings("b")
        b["media"][0]["tracks"][0]["recording"]["id"]="00000000-0000-4000-8000-000000000099"
        self.assertIsNone(self.select(a,b)[0])

    def test_missing_recording_with_different_text(self):
        a,b=self.with_recordings("a"),self.with_recordings("b")
        del b["media"][0]["tracks"][0]["recording"]
        b["media"][0]["tracks"][0]["title"]="Different"
        self.assertIsNone(self.select(a,b)[0])

    def test_same_recordings_different_album(self):
        a,b=self.with_recordings("a"),self.with_recordings("b")
        b["title"]="Compilation"
        self.assertIsNone(self.select(a,b)[0])

    def test_conflict_with_missing_third_recording(self):
        a,b,c=self.with_recordings("a"),self.with_recordings("b"),candidate("c")
        b["media"][0]["tracks"][0]["recording"]["id"]="00000000-0000-4000-8000-000000000099"
        self.assertIsNone(self.select(a,b,c)[0])

if __name__=="__main__":
    unittest.main()
