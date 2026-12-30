"""Background updater for public GitHub releases of Jellyfish Parental Controls."""
import base64
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from version import APP_VERSION

REPOSITORY = "MaciekGos/Jellyfish-Parental-Controls"
LATEST_RELEASE_API = (
    "https://api.github.com/repos/" + REPOSITORY + "/releases/latest"
)
# Nowa nazwa jest preferowana; stara zostaje dla wydan sprzed zmiany nazwy.
INSTALLER_ASSET_NAMES = (
    "JellyfishSetup-Windowsx64.exe",
    "JellyfishSetup.exe",
)
# Nowe wydania maja maly instalator (~20 MB) + payload.zip obok niego.
# Starsze wydania (bez tego assetu) dzialaja dalej jako jeden duzy exe.
PAYLOAD_ASSET_NAME = "payload.zip"
# Pin the self-signed release certificate; update this together with signer rotation.
EXPECTED_SIGNER_THUMBPRINT = "CCCA6FA1329A256308A22F0FBE3D461D055CA5C2"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
PENDING_RETRY_SECONDS = 24 * 60 * 60
REQUEST_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 90
MAX_RELEASE_JSON_BYTES = 2 * 1024 * 1024
MAX_INSTALLER_BYTES = 1024 * 1024 * 1024
_MUTEX_NAME = "Global\\JellyfishPC.ReleaseUpdater"
_PENDING_MARKER_NAME = "pending_update.json"
_LAST_CHECK_NAME = "last_update_check.json"
_VERSION_RE = re.compile(
    r"^(?:[Oo]pen[_-])?[vV]?(\d{1,6})\.(\d{1,6})\.(\d{1,6})"
    r"(?:[-+][0-9A-Za-z.-]{1,32})?$"
)
_DOWNLOAD_HOSTS = {
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
}
_worker_started = False
_worker_lock = threading.Lock()


def _log(message, exc=None):
    try:
        import debug_log
        debug_log.log("updater", exc, detail=message)
    except Exception:
        pass


def _parse_version(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    match = _VERSION_RE.fullmatch(value.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def _version_text(version):
    return ".".join(str(part) for part in version)


def _candidate_from_release(release):
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None

    tag = release.get("tag_name")
    version = _parse_version(tag)
    if version is None:
        raise ValueError("The latest release has an unsupported version tag")

    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("The latest release has no valid asset list")
    matches = []
    for asset_name in INSTALLER_ASSET_NAMES:
        named = [
            asset for asset in assets
            if isinstance(asset, dict) and asset.get("name") == asset_name
        ]
        if len(named) > 1:
            raise ValueError(
                f"The latest release contains more than one {asset_name}"
            )
        if named:
            matches = named
            break
    if not matches:
        names = " or ".join(INSTALLER_ASSET_NAMES)
        raise ValueError(
            f"The latest release must contain one of: {names}"
        )

    asset = matches[0]
    try:
        size = int(asset.get("size"))
    except (TypeError, ValueError) as exc:
        raise ValueError("The release installer has no valid size") from exc
    if not 0 < size <= MAX_INSTALLER_BYTES:
        raise ValueError("The release installer size is outside the allowed limit")

    url = asset.get("browser_download_url")
    if not isinstance(url, str):
        raise ValueError("The release installer has no valid download URL")
    parsed = urllib.parse.urlparse(url)
    expected_prefix = f"/{REPOSITORY}/releases/download/"
    if (parsed.scheme != "https" or parsed.hostname != "github.com" or
            not parsed.path.startswith(expected_prefix) or parsed.username or
            parsed.password):
        raise ValueError("The installer URL is not a canonical GitHub release URL")

    digest = asset.get("digest")
    if digest is not None and (
            not isinstance(digest, str) or
            not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)):
        raise ValueError("The release installer has an unsupported digest")

    payload_asset = [
        entry for entry in assets
        if isinstance(entry, dict) and entry.get("name") == PAYLOAD_ASSET_NAME
    ]
    if len(payload_asset) > 1:
        raise ValueError(
            f"The latest release contains more than one {PAYLOAD_ASSET_NAME}"
        )
    payload = None
    if payload_asset:
        payload = _payload_candidate_from_release(payload_asset[0])

    return {
        "tag": tag,
        "version": version,
        "url": url,
        "size": size,
        "digest": digest,
        "payload": payload,
    }


def _payload_candidate_from_release(asset):
    try:
        size = int(asset.get("size"))
    except (TypeError, ValueError) as exc:
        raise ValueError("The release payload has no valid size") from exc
    if not 0 < size <= MAX_INSTALLER_BYTES:
        raise ValueError("The release payload size is outside the allowed limit")

    url = asset.get("browser_download_url")
    if not isinstance(url, str):
        raise ValueError("The release payload has no valid download URL")
    parsed = urllib.parse.urlparse(url)
    expected_prefix = f"/{REPOSITORY}/releases/download/"
    if (parsed.scheme != "https" or parsed.hostname != "github.com" or
            not parsed.path.startswith(expected_prefix) or parsed.username or
            parsed.password):
        raise ValueError("The payload URL is not a canonical GitHub release URL")

    digest = asset.get("digest")
    if digest is not None and (
            not isinstance(digest, str) or
            not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)):
        raise ValueError("The release payload has an unsupported digest")

    return {
        "url": url,
        "size": size,
        "digest": digest,
    }


def _update_directory():
    import paths
    return os.path.join(
        os.path.dirname(paths.DATA_ROOT),
        "Jellyfish Parental Controls Updates",
    )


def _is_installed_executable():
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    import paths
    expected = os.path.abspath(os.path.join(paths.DATA_ROOT, "JellyfishPC.exe"))
    return os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(expected)


def start_background_update_check():
    global _worker_started
    if not _is_installed_executable():
        return False
    with _worker_lock:
        if _worker_started:
            return False
        _worker_started = True
    threading.Thread(
        target=_update_loop,
        name="JellyfishPC-Update-Check",
        daemon=True,
    ).start()
    return True


def _update_loop():
    check_on_start = True
    while True:
        try:
            _check_once(force=check_on_start)
        except Exception as exc:
            _log("Background update check failed", exc)
        check_on_start = False
        time.sleep(CHECK_INTERVAL_SECONDS)


def _acquire_mutex():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    create_mutex.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_bool
    kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    kernel32.ReleaseMutex.restype = ctypes.c_bool
    ctypes.set_last_error(0)
    handle = create_mutex(None, True, _MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return None
    return kernel32, handle


def _release_mutex(mutex):
    if mutex is None:
        return
    kernel32, handle = mutex
    kernel32.ReleaseMutex(handle)
    kernel32.CloseHandle(handle)


def _ensure_update_directory():
    update_dir = _update_directory()
    if not os.path.lexists(update_dir):
        os.mkdir(update_dir)
    stat_result = os.lstat(update_dir)
    if getattr(stat_result, "st_file_attributes", 0) & 0x400:
        raise OSError("The update directory must not be a reparse point")

    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    icacls = os.path.join(system_root, "System32", "icacls.exe")
    result = subprocess.run(
        [
            icacls, update_dir, "/inheritance:r", "/grant:r",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
            "/T", "/C",
        ],
        capture_output=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        details = (result.stderr or result.stdout).decode("mbcs", errors="replace")
        raise OSError(f"Could not secure the update directory: {details[-1000:]}")
    return update_dir


def _read_state(path):
    try:
        with open(path, "r", encoding="utf-8") as state_file:
            value = json.load(state_file)
        return value if isinstance(value, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _log(f"Could not read updater state file {path}", exc)
        return {}


def _write_state(path, value):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as state_file:
        json.dump(value, state_file)
        state_file.flush()
        os.fsync(state_file.fileno())
    os.replace(temporary, path)


def _remove_file(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _finish_pending_update(update_dir):
    marker_path = os.path.join(update_dir, _PENDING_MARKER_NAME)
    marker = _read_state(marker_path)
    if not marker:
        return False

    target_version = _parse_version(marker.get("version"))
    current_version = _parse_version(APP_VERSION)
    try:
        started_at = float(marker.get("started_at", 0))
    except (TypeError, ValueError):
        started_at = 0

    if target_version and current_version and target_version <= current_version:
        _remove_file(marker_path)
        installer_name = marker.get("installer")
        if (isinstance(installer_name, str) and
                os.path.basename(installer_name) == installer_name and
                installer_name.startswith("JellyfishSetup-") and
                installer_name.endswith(".exe")):
            try:
                _remove_file(os.path.join(update_dir, installer_name))
            except OSError:
                pass
        payload_name = marker.get("payload")
        if payload_name == PAYLOAD_ASSET_NAME:
            try:
                _remove_file(os.path.join(update_dir, PAYLOAD_ASSET_NAME))
            except OSError:
                pass
        _log(f"Background update to {marker.get('version')} completed")
        return True

    if started_at and time.time() - started_at < PENDING_RETRY_SECONDS:
        return True

    _remove_file(marker_path)
    return False


def _check_is_due(update_dir):
    state_path = os.path.join(update_dir, _LAST_CHECK_NAME)
    state = _read_state(state_path)
    try:
        last_check = float(state.get("checked_at", 0))
    except (TypeError, ValueError):
        last_check = 0
    return time.time() - last_check >= CHECK_INTERVAL_SECONDS


def _fetch_latest_release():
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"JellyfishPC/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = response.read(MAX_RELEASE_JSON_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            _log(
                "No anonymously accessible latest GitHub release was found; "
                "the repository may be private or have no published release"
            )
            return None
        raise
    if len(payload) > MAX_RELEASE_JSON_BYTES:
        raise ValueError("GitHub release metadata exceeded the allowed size")
    release = json.loads(payload.decode("utf-8"))
    if not isinstance(release, dict):
        raise ValueError("GitHub returned invalid release metadata")
    return release


def _download_release_asset(asset, final_path, label):
    """Pobiera pojedynczy asset wydania GitHub z weryfikacja rozmiaru i SHA-256."""
    part_path = final_path + ".download"
    _remove_file(part_path)

    request = urllib.request.Request(
        asset["url"],
        headers={"User-Agent": f"JellyfishPC/{APP_VERSION}"},
    )
    digest = hashlib.sha256()
    downloaded = 0
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            final_host = urllib.parse.urlparse(response.geturl()).hostname
            if final_host not in _DOWNLOAD_HOSTS:
                raise ValueError(f"GitHub redirected the {label} to an untrusted host")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) != asset["size"]:
                raise ValueError(
                    f"The {label} Content-Length does not match GitHub metadata")

            with open(part_path, "wb") as output_file:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > asset["size"] or downloaded > MAX_INSTALLER_BYTES:
                        raise ValueError(f"The downloaded {label} exceeded its declared size")
                    digest.update(chunk)
                    output_file.write(chunk)
                output_file.flush()
                os.fsync(output_file.fileno())

        if downloaded != asset["size"]:
            raise ValueError(f"The downloaded {label} size does not match GitHub metadata")
        expected_digest = asset.get("digest")
        if expected_digest and digest.hexdigest().lower() != expected_digest[7:].lower():
            raise ValueError(f"The downloaded {label} SHA-256 digest does not match GitHub")
        os.replace(part_path, final_path)
    except Exception:
        try:
            _remove_file(part_path)
        except OSError:
            pass
        raise


def _download_installer(candidate, update_dir):
    payload = candidate.get("payload")
    if payload:
        payload_path = os.path.join(update_dir, PAYLOAD_ASSET_NAME)
        _download_release_asset(payload, payload_path, "payload")

    installer_name = f"JellyfishSetup-{_version_text(candidate['version'])}.exe"
    final_path = os.path.join(update_dir, installer_name)
    part_path = final_path + ".download"
    _remove_file(part_path)
    try:
        _download_release_asset(candidate, part_path, "installer")
        _verify_installer_signature(part_path)
        os.replace(part_path, final_path)
        return final_path, installer_name
    except Exception:
        try:
            _remove_file(part_path)
        except OSError:
            pass
        raise


def _file_matches_asset(path, asset):
    try:
        if os.path.getsize(path) != asset["size"]:
            return False
        expected_digest = asset.get("digest")
        if expected_digest:
            digest = hashlib.sha256()
            with open(path, "rb") as asset_file:
                for chunk in iter(lambda: asset_file.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest().lower() != expected_digest[7:].lower():
                return False
        return True
    except OSError:
        return False


def _cached_installer(candidate, update_dir, state):
    if (state.get("downloaded_url") != candidate["url"] or
            state.get("downloaded_version") != candidate["tag"]):
        return None

    installer_name = f"JellyfishSetup-{_version_text(candidate['version'])}.exe"
    installer_path = os.path.join(update_dir, installer_name)
    try:
        if not _file_matches_asset(installer_path, candidate):
            return None

        payload = candidate.get("payload")
        if payload:
            payload_path = os.path.join(update_dir, PAYLOAD_ASSET_NAME)
            if not _file_matches_asset(payload_path, payload):
                return None

        _verify_installer_signature(installer_path)
        return installer_path, installer_name
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _log("Could not reuse cached update installer; it will be downloaded again", exc)
        return None


def _verify_installer_signature(path):
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    powershell = os.path.join(
        system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )
    safe_path = path.replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop';"
        f"$sig=Get-AuthenticodeSignature -LiteralPath '{safe_path}';"
        "if ($null -eq $sig.SignerCertificate) { exit 11 };"
        f"if ($sig.SignerCertificate.Thumbprint -ne "
        f"'{EXPECTED_SIGNER_THUMBPRINT}') {{ exit 12 }};"
        "if (($sig.Status.ToString() -ne 'Valid') -and "
        "($sig.Status.ToString() -ne 'UnknownError')) { exit 13 };"
        "exit 0"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        [
            powershell, "-NoLogo", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded,
        ],
        capture_output=True,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        details = (result.stderr or result.stdout).decode("mbcs", errors="replace")
        raise ValueError(
            "The installer Authenticode signature did not match the pinned "
            f"publisher certificate: {details[-1000:]}"
        )


def _launch_installer(installer_path, update_dir, version, installer_name,
                      payload_name=None):
    marker_path = os.path.join(update_dir, _PENDING_MARKER_NAME)
    marker = {
        "version": version,
        "installer": installer_name,
        "started_at": time.time(),
    }
    if payload_name == PAYLOAD_ASSET_NAME:
        marker["payload"] = PAYLOAD_ASSET_NAME
    _write_state(marker_path, marker)

    environment = os.environ.copy()
    environment["TEMP"] = update_dir
    environment["TMP"] = update_dir
    environment["TMPDIR"] = update_dir
    try:
        subprocess.Popen(
            [installer_path, "--silent", "--preserve-data", "--self-update"],
            cwd=update_dir,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        _remove_file(marker_path)
        raise


def _check_once(force=False):
    if not _is_installed_executable():
        return
    mutex = _acquire_mutex()
    if mutex is None:
        return

    try:
        update_dir = _ensure_update_directory()
        if _finish_pending_update(update_dir):
            return
        if not force and not _check_is_due(update_dir):
            return
        state_path = os.path.join(update_dir, _LAST_CHECK_NAME)
        state = _read_state(state_path)
        state["checked_at"] = time.time()
        _write_state(state_path, state)

        release = _fetch_latest_release()
        if release is None:
            return
        candidate = _candidate_from_release(release)
        if candidate is None:
            return

        current_version = _parse_version(APP_VERSION)
        if current_version is None:
            raise ValueError(f"Unsupported installed app version: {APP_VERSION!r}")
        if candidate["version"] <= current_version:
            return

        cached_installer = _cached_installer(candidate, update_dir, state)
        if cached_installer is None:
            installer_path, installer_name = _download_installer(candidate, update_dir)
            state["downloaded_url"] = candidate["url"]
            state["downloaded_version"] = candidate["tag"]
            _write_state(state_path, state)
        else:
            installer_path, installer_name = cached_installer
        _launch_installer(
            installer_path,
            update_dir,
            candidate["tag"],
            installer_name,
            payload_name=PAYLOAD_ASSET_NAME if candidate.get("payload") else None,
        )
        _log(f"Started background update to {candidate['tag']}")
    finally:
        _release_mutex(mutex)
