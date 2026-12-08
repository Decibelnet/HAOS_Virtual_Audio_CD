"""Production configuration validation and offline fallback artwork tests."""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from production_config import validate_options, validate_development_options, DIAGNOSTICS, PUBLIC_OPTIONS
from artwork import fallback_cover

class ProductionTests(unittest.TestCase):
    def test_production_defaults(self):
        opts=validate_options({"sonic_password":"a test password"})
        self.assertEqual((opts["presentation_protocol"],opts["reading_mode"],opts["scheduler"]),("opensubsonic","fast","adaptive"))
        self.assertTrue(opts["fallback_artwork"])
        self.assertFalse(opts["auto_metadata"])
        self.assertFalse(opts["auto_artwork"])
        self.assertFalse(opts["mqtt_companion"])

    def test_paranoia_cache_model(self):
        self.assertEqual(validate_options({"sonic_password":"test"})["paranoia_cache_sectors"],-1)
        for mode in ("fast","balanced","secure"):
            for value in (-1,300,600,900,1200):
                with self.subTest(mode=mode,value=value):
                    opts=validate_options({"sonic_password":"test","reading_mode":mode,"paranoia_cache_sectors":value})
                    self.assertEqual(opts["paranoia_cache_sectors"],value)
                    self.assertEqual(opts["cache_size_mib"],32)
        for value in (True,False,0,-2,299,301,1201,"300",300.0,None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError,"paranoia_cache_sectors"):
                    validate_options({"sonic_password":"test","paranoia_cache_sectors":value})

    def test_verified_modes(self):
        for mode in ("balanced","secure"):
            opts=validate_options({"sonic_password":"test","reading_mode":mode})
            self.assertEqual(opts["reading_mode"],mode)
            self.assertEqual(opts["scheduler"],"adaptive")

    def test_existing_configuration(self):
        raw=dict(sonic_username="cd",sonic_password="existing password",optical_device="/dev/sr0",
                 presentation_protocol="opensubsonic",reading_mode="fast",scheduler="adaptive",
                 cache_size_mib=32,dynamic_webdav=True,auto_metadata=True,auto_artwork=True,mqtt_companion=True)
        result=validate_options(raw)
        for key,value in raw.items():
            self.assertEqual(result[key],value)

    def test_invalid_credentials(self):
        for password in ("","  ",None,123,"bad\npassword","a"*1025):
            with self.subTest(password_type=type(password).__name__):
                with self.assertRaisesRegex(ValueError,"sonic_password"):
                    validate_options({"sonic_password":password})

    def test_invalid_configuration(self):
        for raw in ({"cache_size_mib":True},{"cache_size_mib":129},
                    {"reading_mode":"invalid"},{"auto_artwork":True},{"mqtt_companion":"false"},{"presentation_protocol":"invalid"}):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    validate_options({"sonic_password":"test",**raw})

    def test_explicit_legacy_webdav(self):
        opts=validate_development_options({"presentation_protocol":"webdav","dynamic_webdav":False,"scheduler":"legacy"})
        self.assertEqual(opts["scheduler"],"legacy")

    def test_retired_options_cannot_activate_diagnostics(self):
        raw={"sonic_password":"test","scheduler":"legacy","dynamic_webdav":False,
             **dict.fromkeys(DIAGNOSTICS,True)}
        opts=validate_options(raw)
        self.assertEqual(opts["scheduler"],"adaptive")
        self.assertTrue(opts["dynamic_webdav"])
        self.assertTrue(all(opts[k] is False for k in DIAGNOSTICS))

    def test_public_schema_matches_runtime(self):
        # Config schema is intentionally flat; check the exposed keys without PyYAML.
        config=(Path(__file__).resolve().parents[1]/"virtual_audio_cd"/"config.yaml").read_text()
        schema=config.split("\nschema:\n",1)[1]
        keys={line.strip().split(":",1)[0] for line in schema.splitlines()
              if line.startswith("  ") and not line.startswith("    ")}
        self.assertEqual(keys,PUBLIC_OPTIONS)
        self.assertIn("reading_mode: list(fast|balanced|secure)",schema)

    def test_english_labels_cover_public_schema(self):
        # Translation format is intentionally flat and uses one line per field.
        path=Path(__file__).resolve().parents[1]/"virtual_audio_cd"/"translations"/"en.yaml"
        lines=path.read_text().splitlines()
        self.assertEqual(lines[0],"configuration:")
        labels={}
        current=None
        for line in lines[1:]:
            if line.startswith("  ") and not line.startswith("    "):
                current=line.strip().rstrip(":")
                self.assertNotIn(current,labels)
                labels[current]={}
            elif line.startswith("    "):
                key,value=line.strip().split(":",1)
                labels[current][key]=value.strip()
        self.assertEqual(set(labels),PUBLIC_OPTIONS)
        for fields in labels.values():
            self.assertEqual(set(fields),{"name","description"})
            self.assertTrue(all(fields.values()))

    def test_missing_and_invalid_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"cover.jpg"
            self.assertIsNone(fallback_cover(path))
            path.write_bytes(b"not an image")
            self.assertIsNone(fallback_cover(path))

    def test_bundled_fallback(self):
        cover=fallback_cover()
        self.assertIsNotNone(cover,"The approved fallback.jpg must be included in the release")
        self.assertEqual(cover[0],"image/jpeg")

if __name__=="__main__":
    unittest.main()
