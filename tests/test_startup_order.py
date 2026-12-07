"""Fresh-process startup ordering regression; no hardware or broker required."""
import subprocess
import sys
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "virtual_audio_cd"

class StartupOrderTests(unittest.TestCase):
    def test_recovery_and_typing_ready_before_companion(self):
        script = """
import sys
from unittest.mock import patch
import dynamic_webdav
import companion
class StopBeforeHardware(Exception):
    pass
def check(enabled):
    assert enabled is True
    assert hasattr(sys.modules["typing"], "ClassVar")
    recovery = sys.modules["metadata_recovery"].Recovery
    assert recovery("disc", []).interval == 10
    raise StopBeforeHardware
with patch.object(companion, "Companion", side_effect=check) as start:
    try:
        dynamic_webdav.run(None, None, None, int(sys.argv[1])*1024*1024,
                           mqtt_companion=True)
    except StopBeforeHardware:
        pass
    else:
        raise AssertionError("Companion was not reached")
    start.assert_called_once_with(True)
"""
        # Avoid importing unittest.mock before the production module in the
        # fresh interpreter: it can otherwise preload typing and mask the race.
        script = script.replace("from unittest.mock import patch\nimport dynamic_webdav",
                                "import dynamic_webdav\nfrom unittest.mock import patch")
        for capacity in (32, 64):
            with self.subTest(capacity=capacity):
                result = subprocess.run([sys.executable, "-c", script, str(capacity)],
                                        cwd=APP, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == "__main__":
    unittest.main()
