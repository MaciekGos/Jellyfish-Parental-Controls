import unittest
from unittest.mock import call, patch

from installer import setup_core


class InstallationTreeSecurityTests(unittest.TestCase):
    def test_watchdog_start_failure_is_reported(self):
        with patch.object(setup_core, "DRYRUN", False), \
                patch.object(setup_core, "_sys32", return_value="schtasks.exe"), \
                patch.object(setup_core, "run", return_value=1) as run:
            with self.assertRaisesRegex(RuntimeError, "Could not start"):
                setup_core.start_watchdog()

        run.assert_called_once_with([
            "schtasks.exe", "/run", "/tn", "JellyfishPCWatchdog"])

    def test_resets_then_restricts_installation_acl_before_tasks(self):
        icacls = r"C:\Windows\System32\icacls.exe"
        with patch.object(setup_core, "DRYRUN", False), \
                patch.object(setup_core.os.path, "isdir", return_value=True), \
                patch.object(setup_core, "_sys32", return_value=icacls), \
                patch.object(setup_core, "run", return_value=0) as run:
            setup_core.secure_installation_tree()

        self.assertEqual(run.call_args_list, [
            call([icacls, setup_core.APP_DIR, "/reset", "/T", "/C"]),
            call([icacls, setup_core.APP_DIR, "/inheritance:r", "/grant:r",
                  "*S-1-5-18:(OI)(CI)F",
                  "*S-1-5-32-544:(OI)(CI)F"]),
        ])

    def test_acl_failure_prevents_installation_from_continuing(self):
        with patch.object(setup_core, "DRYRUN", False), \
                patch.object(setup_core.os.path, "isdir", return_value=True), \
                patch.object(setup_core, "_sys32", return_value="icacls.exe"), \
                patch.object(setup_core, "run", side_effect=[0, 1]) as run:
            with self.assertRaisesRegex(RuntimeError, "refusing to register"):
                setup_core.secure_installation_tree()

        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
