import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from installer import setup_core
import updater
from updater import (
    _cached_installer,
    _candidate_from_release,
    _parse_version,
    _version_text,
)


class ReleaseMetadataTests(unittest.TestCase):
    def test_release_tag_versions_are_parsed_and_normalized(self):
        self.assertEqual(_parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(_parse_version("1.2.3"), (1, 2, 3))
        self.assertEqual(_parse_version("v1.2.3-beta.1"), (1, 2, 3))
        # Wydania w tym repozytorium mają tagi w formacie "Open_1.2.6".
        self.assertEqual(_parse_version("Open_1.2.6"), (1, 2, 6))
        self.assertEqual(_parse_version("open-1.2.6"), (1, 2, 6))
        self.assertEqual(_parse_version("Open_v1.2.6"), (1, 2, 6))
        self.assertIsNone(_parse_version("latest"))
        self.assertEqual(_version_text((1, 2, 3)), "1.2.3")

    def test_candidate_requires_exact_github_installer_asset(self):
        release = {
            "tag_name": "v1.3.0",
            "draft": False,
            "prerelease": False,
            "assets": [{
                "name": "JellyfishSetup.exe",
                "size": 1234,
                "browser_download_url": (
                    "https://github.com/MaciekGos/Jellyfish-Parental-Controls/"
                    "releases/download/v1.3.0/JellyfishSetup.exe"
                ),
                "digest": "sha256:" + ("a" * 64),
            }],
        }

        candidate = _candidate_from_release(release)

        self.assertEqual(candidate["version"], (1, 3, 0))
        self.assertEqual(candidate["size"], 1234)
        self.assertEqual(candidate["digest"], "sha256:" + ("a" * 64))

    def test_candidate_rejects_noncanonical_download_host(self):
        release = {
            "tag_name": "v1.3.0",
            "assets": [{
                "name": "JellyfishSetup.exe",
                "size": 10,
                "browser_download_url": "https://example.com/JellyfishSetup.exe",
            }],
        }
        with self.assertRaises(ValueError):
            _candidate_from_release(release)

    def test_linux_candidate_accepts_new_and_legacy_asset_names(self):
        def release(asset_name):
            return {
                "tag_name": "v1.3.0",
                "assets": [{
                    "name": asset_name,
                    "size": 10,
                    "browser_download_url": (
                        "https://github.com/MaciekGos/Jellyfish-Parental-Controls/"
                        f"releases/download/v1.3.0/{asset_name}"
                    ),
                }],
            }

        new_name = "JellyfishSetup-FlowOSx64.pkg"
        old_names = ["JellyfishSetup-FlowOSx64.run", "JellyfishSetup-Arch.run"]
        with patch.object(updater, "INSTALLER_ASSET_NAMES", updater.LINUX_ASSET_NAMES):
            self.assertEqual(
                _candidate_from_release(release(new_name))["version"], (1, 3, 0)
            )
            for old_name in old_names:
                self.assertEqual(
                    _candidate_from_release(release(old_name))["version"], (1, 3, 0)
                )

            both = release(new_name)
            both["assets"].append(release(old_names[0])["assets"][0])
            self.assertTrue(
                _candidate_from_release(both)["url"].endswith("/" + new_name)
            )

    def test_linux_installer_payload_checksum_is_verified(self):
        payload = b"embedded payload"
        checksum = hashlib.sha256(payload).hexdigest()
        header = (
            "#!/usr/bin/env bash\n"
            f'PAYLOAD_SHA256="{checksum}"\n'
            "__JELLYFISHPC_PAYLOAD_BELOW__\n"
        ).encode("utf-8")
        path = None
        try:
            with tempfile.NamedTemporaryFile(delete=False) as installer_file:
                path = installer_file.name
                installer_file.write(header + payload)
            updater._verify_linux_installer(path)

            with open(path, "wb") as installer_file:
                installer_file.write(header + b"tampered")
            with self.assertRaises(ValueError):
                updater._verify_linux_installer(path)
        finally:
            if path:
                os.unlink(path)

    def test_linux_launch_uses_pkexec_and_self_update(self):
        with tempfile.TemporaryDirectory() as update_dir, \
                patch.object(updater, "IS_WINDOWS", False), \
                patch.object(updater.os, "geteuid", return_value=1000, create=True), \
                patch.object(updater.shutil, "which", side_effect=(
                    lambda name: "/usr/bin/pkexec" if name == "pkexec" else None
                )), \
                patch.object(updater.subprocess, "Popen") as popen:
            updater._launch_installer(
                "/tmp/JellyfishSetup-1.2.8.run",
                update_dir,
                "v1.2.8",
                "JellyfishSetup-1.2.8.run",
            )

        command = popen.call_args.args[0]
        self.assertEqual(
            command[:3],
            ["/usr/bin/pkexec", "/bin/sh", "/tmp/JellyfishSetup-1.2.8.run"],
        )
        self.assertIn("--yes", command)
        self.assertIn("--self-update", command)

    def test_cached_installer_requires_same_url_and_valid_file(self):
        contents = b"verified installer"
        digest = hashlib.sha256(contents).hexdigest()
        candidate = {
            "tag": "v1.3.0",
            "version": (1, 3, 0),
            "url": "https://github.com/MaciekGos/Jellyfish-Parental-Controls/"
                   "releases/download/v1.3.0/JellyfishSetup.exe",
            "size": len(contents),
            "digest": "sha256:" + digest,
        }
        with tempfile.TemporaryDirectory() as update_dir:
            installer_name = "JellyfishSetup-1.3.0.exe"
            installer_path = os.path.join(update_dir, installer_name)
            with open(installer_path, "wb") as installer_file:
                installer_file.write(contents)

            state = {
                "downloaded_url": candidate["url"],
                "downloaded_version": candidate["tag"],
            }
            with patch.object(updater, "_verify_installer_signature") as verify:
                self.assertEqual(
                    _cached_installer(candidate, update_dir, state),
                    (installer_path, installer_name),
                )
                verify.assert_called_once_with(installer_path)

                verify.reset_mock()
                state["downloaded_url"] = "https://github.com/another-release.exe"
                self.assertIsNone(_cached_installer(candidate, update_dir, state))
                verify.assert_not_called()

                state["downloaded_url"] = candidate["url"]
                with open(installer_path, "wb") as installer_file:
                    installer_file.write(b"corrupted")
                self.assertIsNone(_cached_installer(candidate, update_dir, state))
                verify.assert_not_called()

    def test_update_check_persists_url_and_reuses_download(self):
        contents = b"verified installer"
        release_url = (
            "https://github.com/MaciekGos/Jellyfish-Parental-Controls/"
            "releases/download/v1.3.0/JellyfishSetup.exe"
        )
        release = {
            "tag_name": "v1.3.0",
            "draft": False,
            "prerelease": False,
            "assets": [{
                "name": "JellyfishSetup.exe",
                "size": len(contents),
                "browser_download_url": release_url,
                "digest": "sha256:" + hashlib.sha256(contents).hexdigest(),
            }],
        }

        with tempfile.TemporaryDirectory() as update_dir:
            installer_name = "JellyfishSetup-1.3.0.exe"
            installer_path = os.path.join(update_dir, installer_name)

            def download(_candidate, _directory):
                with open(installer_path, "wb") as installer_file:
                    installer_file.write(contents)
                return installer_path, installer_name

            patches = (
                patch.object(updater, "_is_installed_executable", return_value=True),
                patch.object(updater, "_acquire_mutex", return_value=object()),
                patch.object(updater, "_release_mutex"),
                patch.object(updater, "_ensure_update_directory", return_value=update_dir),
                patch.object(updater, "_finish_pending_update", return_value=False),
                patch.object(updater, "_check_is_due", return_value=True),
                patch.object(updater, "_fetch_latest_release", return_value=release),
                patch.object(updater, "_download_installer", side_effect=download),
                patch.object(updater, "_verify_installer_signature"),
                patch.object(updater, "_launch_installer"),
                patch.object(updater, "APP_VERSION", "1.2.2"),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4], \
                    patches[5], patches[6], patches[7] as download_mock, \
                    patches[8], patches[9], patches[10]:
                updater._check_once()
                state_path = os.path.join(update_dir, "last_update_check.json")
                with open(state_path, encoding="utf-8") as state_file:
                    state = json.load(state_file)
                self.assertEqual(state["downloaded_url"], release_url)
                self.assertEqual(state["downloaded_version"], "v1.3.0")

                updater._check_once()
                download_mock.assert_called_once()

    def test_startup_check_bypasses_daily_throttle(self):
        with tempfile.TemporaryDirectory() as update_dir, \
                patch.object(updater, "_is_installed_executable", return_value=True), \
                patch.object(updater, "_acquire_mutex", return_value=object()), \
                patch.object(updater, "_release_mutex"), \
                patch.object(updater, "_ensure_update_directory", return_value=update_dir), \
                patch.object(updater, "_finish_pending_update", return_value=False), \
                patch.object(updater, "_check_is_due", return_value=False), \
                patch.object(updater, "_fetch_latest_release", return_value=None) as fetch:
            updater._check_once(force=True)

        fetch.assert_called_once_with()


class UpdateInstallTests(unittest.TestCase):
    def test_update_cleanup_preserves_user_directories(self):
        with tempfile.TemporaryDirectory() as app_dir:
            preserved = ("config", "data", "assets")
            for name in preserved:
                folder = os.path.join(app_dir, name)
                os.makedirs(folder)
                with open(os.path.join(folder, "keep.txt"), "w", encoding="utf-8") as f:
                    f.write(name)
            obsolete = os.path.join(app_dir, "old_module.py")
            with open(obsolete, "w", encoding="utf-8") as f:
                f.write("old")

            with patch.object(setup_core, "APP_DIR", app_dir), \
                    patch.object(setup_core, "delete_tasks"):
                setup_core.cleanup_previous(preserve_data=True)

            self.assertFalse(os.path.exists(obsolete))
            for name in preserved:
                with open(os.path.join(app_dir, name, "keep.txt"), encoding="utf-8") as f:
                    self.assertEqual(f.read(), name)

    def test_update_extract_preserves_data_and_custom_assets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = os.path.join(temp_dir, "install")
            for relative in (
                "config/settings.json",
                "data/profiles/child.json",
                "assets/logo.png",
            ):
                path = os.path.join(destination, *relative.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("existing")

            payload = os.path.join(temp_dir, "payload.zip")
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("JellyfishPC.exe", "updated")
                archive.writestr("config/settings.json", "release-default")
                archive.writestr("data/profiles/child.json", "release-default")
                archive.writestr("assets/logo.png", "release-default")
                archive.writestr("assets/new-icon.png", "new-default")

            setup_core.extract_payload(
                payload, destination, lambda _fraction, _name: None,
                preserve_user_data=True,
            )

            with open(os.path.join(destination, "JellyfishPC.exe"),
                      encoding="utf-8") as executable:
                self.assertEqual(executable.read(), "updated")
            for relative in (
                "config/settings.json",
                "data/profiles/child.json",
                "assets/logo.png",
            ):
                path = os.path.join(destination, *relative.split("/"))
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "existing")
            self.assertTrue(os.path.isfile(os.path.join(destination, "assets", "new-icon.png")))

    def test_invalid_archive_path_is_rejected_before_install(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload = os.path.join(temp_dir, "payload.zip")
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("../outside.txt", "no")

            with self.assertRaises(ValueError):
                setup_core.validate_payload_archive(payload, temp_dir)
            self.assertFalse(os.path.exists(os.path.join(temp_dir, "outside.txt")))


if __name__ == "__main__":
    unittest.main()
