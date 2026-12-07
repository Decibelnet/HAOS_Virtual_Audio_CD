"""Offline regression tests for MusicBrainz selection preferences."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "virtual_audio_cd")
)

from metadata_diagnostic import select_exact
from production_config import validate_options
import metadata_cache as cache


DISC = "Xi8v0fBOHAUQiRdN0hIOWqks0Wk-"
TOC = [(1, 0, 150)]

US_ID = "860287b7-ff56-4c12-a346-da2722414aed"
XE_ID = "5cebccf5-04fe-35dd-b87f-021ae43ba0c0"
GB_ID = "1f092fb8-5267-3b80-939b-6002600d380c"

RECORDING = "12345678-1234-1234-1234-123456789abc"


def release(rid, title, country, date, disc=1,
            recording=RECORDING, total_discs=1):

    credit = [{"name": "Leonard Cohen"}]

    medium = {
        "position": disc,
        "discs": [{"id": DISC}],
        "tracks": [{
            "position": 1,
            "title": "The Future",
            "length": 2000,
            "artist-credit": credit,
            "recording": {
                "id": recording,
                "title": "The Future",
                "artist-credit": credit,
            },
        }],
    }

    media = [
        {"position": n, "discs": [], "tracks": []}
        for n in range(1, total_discs + 1)
    ]
    media[disc - 1] = medium

    return {
        "id": rid,
        "title": title,
        "country": country,
        "date": date,
        "status": "Official",
        "artist-credit": credit,
        "cover-art-archive": {"front": True},
        "media-count": total_discs,
        "media": media,
    }


def candidates():
    return [
        release(US_ID, "The Future", "US", "1992-11-24"),
        release(XE_ID, "The Future", "XE", "1992"),
        release(
            GB_ID, "The Collection", "GB", "2008-06-30",
            disc=4, total_discs=4
        ),
    ]


class SelectionTests(unittest.TestCase):

    def select(self, releases, country="none", standalone=True):
        return select_exact(
            {"releases": releases},
            DISC,
            TOC,
            preferred_country=country,
            prefer_standalone=standalone,
        )

    def test_uk_prefers_european_standalone_album(self):
        meta, reason = self.select(candidates(), "GB")
        self.assertIsNotNone(meta)
        self.assertEqual(meta[1]["album"], "The Future")
        self.assertEqual(meta[1]["release_id"], XE_ID)
        self.assertEqual(meta[1]["disc"], "1")

    def test_uk_without_standalone_preference(self):
        meta, reason = self.select(candidates(), "GB", False)
        self.assertIsNotNone(meta)
        self.assertEqual(meta[1]["album"], "The Collection")
        self.assertEqual(meta[1]["release_id"], GB_ID)
        self.assertEqual(meta[1]["disc"], "4")

    def test_us_preference(self):
        meta, reason = self.select(candidates(), "US")
        self.assertEqual(meta[1]["release_id"], US_ID)

    def test_no_country_standalone_enabled(self):
        meta, reason = self.select(candidates())
        self.assertIsNotNone(meta)
        self.assertEqual(meta[1]["album"], "The Future")

    def test_original_ambiguity_behaviour(self):
        meta, reason = self.select(candidates(), "none", False)
        self.assertIsNone(meta)
        self.assertIn("ambiguous", reason)

    def test_unique_match_ignores_country_preference(self):
        meta, reason = self.select(candidates()[:1], "JP")
        self.assertEqual(meta[1]["release_id"], US_ID)

    def test_equivalent_releases(self):
        meta, reason = self.select(candidates()[:2], "GB")
        self.assertEqual(meta[1]["release_id"], XE_ID)

    def test_recording_conflict_remains_ambiguous(self):
        releases = candidates()
        releases[2]["media"][3]["tracks"][0]["recording"]["id"] = (
            "87654321-4321-4321-4321-cba987654321"
        )
        meta, reason = self.select(releases, "GB")
        self.assertIsNone(meta)
        self.assertIn("conflicting recording MBIDs", reason)

    def test_missing_duration_remains_ambiguous(self):
        releases = candidates()
        releases[0]["media"][0]["tracks"][0].pop("length")
        meta, reason = self.select(releases, "GB")
        self.assertIsNone(meta)
        self.assertIn("missing track durations", reason)

    def test_no_exact_match(self):
        meta, reason = self.select([], "GB")
        self.assertIsNone(meta)
        self.assertEqual(reason, "no exact match")

    def test_response_order_independence(self):
        first, _ = self.select(candidates(), "GB")
        second, _ = self.select(
            list(reversed(candidates())), "GB"
        )
        self.assertEqual(first, second)


class CacheTests(unittest.TestCase):

    def test_preferences_have_independent_cache_paths(self):
        paths = {
            cache.cache_path(DISC, "none", False),
            cache.cache_path(DISC, "none", True),
            cache.cache_path(DISC, "GB", True),
            cache.cache_path(DISC, "GB", False),
            cache.cache_path(DISC, "US", True),
        }
        self.assertEqual(len(paths), 5)

    def test_legacy_cache_path_preserved(self):
        self.assertEqual(
            cache.cache_path(DISC).name,
            DISC + ".json"
        )

    def test_cached_metadata_isolated_by_preferences(self):
        meta, _ = select_exact(
            {"releases": candidates()},
            DISC, TOC,
            preferred_country="GB",
            prefer_standalone=True,
        )

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(cache, "ROOT", Path(tmp)):
                cache.save(DISC, TOC, meta, "GB", True)

                self.assertEqual(
                    cache.load(DISC, TOC, "GB", True), meta
                )
                self.assertIsNone(
                    cache.load(DISC, TOC, "US", True)
                )
                self.assertIsNone(
                    cache.load(DISC, TOC, "GB", False)
                )
                self.assertIsNone(
                    cache.load(DISC, TOC, "none", False)
                )


class ConfigurationTests(unittest.TestCase):

    def test_defaults(self):
        options = validate_options({"sonic_password": "test"})
        self.assertEqual(options["preferred_country"], "none")
        self.assertTrue(options["prefer_standalone"])

    def test_explicit_preferences(self):
        options = validate_options({
            "sonic_password": "test",
            "preferred_country": "GB",
            "prefer_standalone": False,
        })
        self.assertEqual(options["preferred_country"], "GB")
        self.assertFalse(options["prefer_standalone"])

    def test_invalid_country(self):
        with self.assertRaises(ValueError):
            validate_options({
                "sonic_password": "test",
                "preferred_country": "invalid",
            })

    def test_invalid_standalone_option(self):
        with self.assertRaises(ValueError):
            validate_options({
                "sonic_password": "test",
                "prefer_standalone": "true",
            })


if __name__ == "__main__":
    unittest.main()
