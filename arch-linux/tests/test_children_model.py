"""Testy modelu „dziecko z wieloma urządzeniami”.

Sprawdzają, że stare wiersze (bez child_id/devices) zachowują się jak dawniej,
a nowe grupują kilka urządzeń pod jednym limitem i że konwersja starych
danych scala wpisy zamiast je gubić.
"""

import unittest
from unittest.mock import patch

import appwrite_client as ac
import appwrite_schema as S


class DevicesNormalizationTest(unittest.TestCase):

    def test_old_row_falls_back_to_own_device(self):
        devices = ac._norm_devices("", "Kasia", "Kasia")
        self.assertEqual(devices, [{"device_id": "Kasia", "name": "Kasia"}])

    def test_new_row_keeps_all_devices(self):
        devices = ac._norm_devices(
            '[{"device_id": "PC1", "name": "Komputer"}, {"device_id": "PHONE"}]',
            "child1", "Zosia")
        self.assertEqual(devices, [
            {"device_id": "PC1", "name": "Komputer"},
            {"device_id": "PHONE", "name": "PHONE"},
        ])

    def test_broken_json_does_not_crash(self):
        self.assertEqual(ac._norm_devices("{nie json", "Kasia", "Kasia"),
                         [{"device_id": "Kasia", "name": "Kasia"}])


class ListChildrenTest(unittest.TestCase):

    def _row(self, **kw):
        row = {
            "device_id": kw.get("device_id", ""),
            "display_name": kw.get("display_name", ""),
            "role": "child",
            "daily_limit_minutes": 60,
            "weekly_limits": "{}",
            "today_used_minutes": 10,
            "remaining_minutes": 50,
            "last_updated": 0,
            "commands": "{}",
        }
        if "child_id" in kw:
            row["child_id"] = kw["child_id"]
        if "devices" in kw:
            row["devices"] = kw["devices"]
        return row

    def test_groups_devices_under_child(self):
        rows = [self._row(device_id="c1", child_id="c1", display_name="Zosia",
                          devices='[{"device_id":"PC","name":"Komputer"},'
                                  '{"device_id":"TEL","name":"Telefon"}]')]
        with patch.object(ac, "_list_rows", return_value=(True, rows)):
            ok, children = ac.list_children()
        self.assertTrue(ok)
        self.assertEqual(list(children), ["c1"])
        self.assertEqual(len(children["c1"]["devices"]), 2)

    def test_legacy_rows_stay_separate_children(self):
        rows = [self._row(device_id="Kasia"), self._row(device_id="Tomek")]
        with patch.object(ac, "_list_rows", return_value=(True, rows)):
            ok, children = ac.list_children()
        self.assertTrue(ok)
        self.assertEqual(sorted(children), ["Kasia", "Tomek"])
        self.assertEqual(children["Kasia"]["devices"],
                         [{"device_id": "Kasia", "name": "Kasia"}])


class MergeChildrenTest(unittest.TestCase):

    def test_merges_devices_and_deletes_sources(self):
        rows = {
            "A": {"device_id": "A", "display_name": "Kasia", "role": "child",
                  "devices": '[{"device_id":"PC1","name":"Komputer"}]',
                  "commands": "{}", "weekly_limits": "{}",
                  "today_used_minutes": 0, "remaining_minutes": 0,
                  "daily_limit_minutes": 0, "last_updated": 0},
            "B": {"device_id": "B", "display_name": "Kasia", "role": "child",
                  "devices": '[{"device_id":"TEL","name":"Telefon"}]',
                  "commands": "{}", "weekly_limits": "{}",
                  "today_used_minutes": 0, "remaining_minutes": 0,
                  "daily_limit_minutes": 0, "last_updated": 0},
        }
        patched = []
        deleted = []

        def get_row(table, row_id):
            for key, row in rows.items():
                if S.row_id_for_device(key) == row_id:
                    return True, dict(row)
            return True, {}

        def patch_row(table, row_id, data):
            patched.append((row_id, data))
            return True

        def delete_row(table, row_id):
            deleted.append(row_id)
            return True

        with patch.object(ac, "is_configured", return_value=True), \
                patch.object(ac, "has_child_columns", return_value=True), \
                patch.object(ac, "_get_row", side_effect=get_row), \
                patch.object(ac, "_patch_row", side_effect=patch_row), \
                patch.object(ac, "_delete_row", side_effect=delete_row):
            merged = ac.merge_children(["A", "B"], name="Kasia")

        self.assertEqual(merged, "A")
        self.assertEqual(deleted, [S.row_id_for_device("B")])
        self.assertEqual(len(patched), 1)
        row_id, data = patched[0]
        self.assertEqual(row_id, S.row_id_for_device("A"))
        self.assertEqual(data["child_id"], "A")
        self.assertIn("TEL", data["devices"])
        self.assertIn("PC1", data["devices"])


if __name__ == "__main__":
    unittest.main()
