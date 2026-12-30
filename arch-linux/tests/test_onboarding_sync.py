import threading
import unittest

import lang
from onboarding_sync import check_child_devices


class CheckChildDevicesTests(unittest.TestCase):
    def test_merge_confirmation_messages_cover_supported_languages(self):
        for key in (
            "merge_device_title",
            "merge_device_confirm",
            "merge_device_prompt_title",
            "merge_device_prompt_body",
            "merge_device_names_label",
            "merge_device_declined",
            "appwrite_logout_note_title",
            "appwrite_child_logout_note",
        ):
            with self.subTest(key=key):
                self.assertEqual(set(lang.STRINGS[key]), set(lang.LANGUAGES))
                self.assertTrue(all(lang.STRINGS[key][code]
                                    for code in lang.LANGUAGES))

    def test_checks_only_child_devices_and_returns_ok(self):
        checked = []
        assignments = [
            ("parent-sid", "parent", "Parent", ""),
            ("child-sid", "child", "Child", "device-1"),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda url, device_id: checked.append((url, device_id)) or False)

        self.assertEqual(outcome, ("ok", None))
        self.assertEqual(checked, [("https://example.test", "device-1")])

    def test_collects_all_duplicate_names(self):
        checked = []
        assignments = [
            ("one", "child", "First", "device-1"),
            ("two", "child", "Second", "device-2"),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda _url, device_id: checked.append(device_id) or True)

        self.assertEqual(outcome, ("duplicates", ["device-1", "device-2"]))
        self.assertEqual(checked, ["device-1", "device-2"])

    def test_checks_a_repeated_device_name_only_once(self):
        checked = []
        assignments = [
            ("one", "child", "First", "device-1"),
            ("two", "child", "Second", "DEVICE-1"),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda _url, device_id: checked.append(device_id) or True)

        self.assertEqual(outcome, ("duplicates", ["device-1"]))
        self.assertEqual(checked, ["device-1"])

    def test_confirmed_merge_skips_that_device_and_checks_the_rest(self):
        checked = []
        assignments = [
            ("one", "child", "First", "device-1"),
            ("two", "child", "Second", "device-2"),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda url, device_id: checked.append(device_id) or False,
            merged_device_ids={"DEVICE-1"})

        self.assertEqual(outcome, ("ok", None))
        self.assertEqual(checked, ["device-2"])

    def test_confirmed_merge_does_not_hide_another_remote_duplicate(self):
        checked = []
        assignments = [
            ("one", "child", "First", "device-1"),
            ("two", "child", "Second", "device-2"),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda url, device_id: checked.append(device_id) or True,
            merged_device_ids={"device-1"})

        self.assertEqual(outcome, ("duplicates", ["device-2"]))
        self.assertEqual(checked, ["device-2"])

    def test_cancellation_prevents_next_request(self):
        cancel_event = threading.Event()
        checked = []

        def check(_url, device_id):
            checked.append(device_id)
            cancel_event.set()
            return False

        outcome = check_child_devices(
            [("one", "child", "First", "device-1"),
             ("two", "child", "Second", "device-2")],
            "https://example.test", cancel_event, check)

        self.assertEqual(outcome, ("cancelled", None))
        self.assertEqual(checked, ["device-1"])

    def test_network_error_propagates_for_retry(self):
        def fail(_url, _device_id):
            raise OSError("network unavailable")

        with self.assertRaisesRegex(OSError, "network unavailable"):
            check_child_devices(
                [("one", "child", "First", "device-1")],
                "https://example.test", threading.Event(), fail)

    def test_retry_after_network_error_can_complete(self):
        attempts = []

        def check(_url, _device_id):
            attempts.append(True)
            if len(attempts) == 1:
                raise OSError("temporary network error")
            return False

        assignments = [("one", "child", "First", "device-1")]
        with self.assertRaises(OSError):
            check_child_devices(
                assignments, "https://example.test", threading.Event(), check)

        self.assertEqual(
            check_child_devices(
                assignments, "https://example.test", threading.Event(), check),
            ("ok", None))
        self.assertEqual(len(attempts), 2)


    def test_device_attached_to_existing_child_skips_name_conflict(self):
        checked = []
        assignments = [
            ("one", "child", "First", "device-1", "child-1"),
            ("two", "child", "Second", "device-2", ""),
        ]

        outcome = check_child_devices(
            assignments, "https://example.test", threading.Event(),
            lambda url, device_id: checked.append(device_id) or False)

        self.assertEqual(outcome, ("ok", None))
        self.assertEqual(checked, ["device-2"])


if __name__ == "__main__":
    unittest.main()
