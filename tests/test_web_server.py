import unittest
from pathlib import Path
from unittest.mock import patch

import server


class WebServerTests(unittest.TestCase):
    def test_health_endpoint_function(self):
        self.assertEqual(server.health()["ok"], True)

    def test_first_key_confirmation_saves_default_c_major(self):
        selected = Path("/tmp/casa-painii-test-intro.mp3")
        saved = {}
        with (
            patch.object(server, "require_current", return_value=selected),
            patch.object(server.engine, "master_status", return_value=(Path("/tmp/master.mp3"), {"version": 1})),
            patch.object(server, "settings", return_value=saved),
            patch.object(server, "save_settings") as save,
        ):
            result = server.confirm_original_key()

        asset_key = server.engine.asset_id(selected)
        self.assertEqual(result, {"confirmed": True})
        self.assertEqual(
            saved["asset_keys"][asset_key],
            {"key": "C Major", "confirmed": True},
        )
        save.assert_called_once_with(saved)

    def test_missing_per_asset_settings_have_safe_defaults(self):
        selected = Path("/tmp/casa-painii-test-intro.mp3")
        with patch.object(server, "settings", return_value={}):
            original, target = server.key_data(selected)
        self.assertEqual(original, {"key": "C Major", "confirmed": False})
        self.assertEqual(target, "D Major")


if __name__ == "__main__":
    unittest.main()
