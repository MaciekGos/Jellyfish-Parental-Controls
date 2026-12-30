import os
import tempfile
import unittest
from unittest.mock import patch

_test_data_root = tempfile.TemporaryDirectory()
os.environ.setdefault("JELLYFISHPC_DATA_ROOT", _test_data_root.name)

import accounts_store


class MatchingDeviceIdTests(unittest.TestCase):
    def test_returns_existing_spelling_for_case_insensitive_match(self):
        accounts = {
            "child-sid": {
                "role": "child",
                "device_id": "Kasia-PC",
            }
        }
        with patch.object(accounts_store, "_load", return_value=accounts):
            self.assertEqual(
                accounts_store.matching_device_id("kasia-pc"), "Kasia-PC")
            self.assertTrue(accounts_store.device_id_taken("KASIA-PC"))

    def test_excludes_the_account_being_edited(self):
        accounts = {
            "child-sid": {
                "role": "child",
                "device_id": "Kasia-PC",
            }
        }
        with patch.object(accounts_store, "_load", return_value=accounts):
            self.assertEqual(
                accounts_store.matching_device_id(
                    "Kasia-PC", exclude_sid="child-sid"),
                "")


if __name__ == "__main__":
    unittest.main()
