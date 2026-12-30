"""Logika instalatora/deinstalatora Jellyfish (bez GUI).

To jest 1:1 przeniesienie tego, co robił installer.iss:
  * zabicie procesów JellyfishPC / Watchdog / Broker,
  * usunięcie starych zadań Harmonogramu,
  * takeown + icacls /reset + rmdir starego folderu (jest zablokowany przez
    folder_protect.py),
  * dla automatycznej aktualizacji zachowanie config\\, data\\ i assets\\,
  * skopiowanie plików do C:\\Program Files\\Jellyfish Parental Controls
    (DOKŁADNIE ta ścieżka, bo tak ma zahardkodowany paths.DATA_ROOT; ten
    proces jest 64-bitowy, więc nie ma przekierowania WOW64),
  * dwa zadania Harmonogramu SYSTEM/HIGHEST: onstart + onlogon,
  * natychmiastowy start Watchdoga,
  * wpis w "Aplikacje i funkcje" + deinstalator (unins000.exe).

Tryb próbny (JF_SETUP_DRYRUN=1 albo system inny niż Windows) niczego nie
rusza w systemie - tylko symuluje kroki, żeby można było testować GUI.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

APP_NAME = "Jellyfish Parental Controls"
APP_DIR = r"C:\Program Files\Jellyfish Parental Controls"
UPDATE_DIR = os.path.join(os.path.dirname(APP_DIR), "Jellyfish Parental Controls Updates")
LOGS_DIR = r"C:\Program Files\Jellyfish Parental Controls Logs"
UNINSTALL_EXE = "unins000.exe"
APP_EXE = "JellyfishPC.exe"
WATCHDOG_EXE = "JellyfishPCWatchdog.exe"
UPDATE_MARKER_NAME = "pending_update.json"
PROCESSES = ("JellyfishPC.exe", "JellyfishPCWatchdog.exe", "JellyfishPCBroker.exe")
TASKS = ("JellyfishPCWatchdog", "JellyfishPCWatchdogLogon", "JellyfishPC", "JellyfishPCBroker")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\JellyfishPC"
# Stary klucz z instalatora Inno Setup (AppId + "_is1") - sprzątamy go przy
# aktualizacji, żeby w "Aplikacje i funkcje" nie było dwóch wpisów.
OLD_INNO_KEYS = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{6C7C2B6E-6E2A-4B49-9B6A-JELLYFISHPC01}_is1",
)
TERMS_URL = "https://jellyfish-controls.netlify.app/terms"
PRIVACY_URL = "https://jellyfish-controls.netlify.app/privacy"

IS_WINDOWS = sys.platform == "win32"
DRYRUN = (not IS_WINDOWS) or os.environ.get("JF_SETUP_DRYRUN") == "1"



def enable_dryrun():
    """Przełącza na tryb próbny: foldery docelowe wskazują na piaskownicę w
    %TEMP%, a polecenia systemowe (taskkill/schtasks/...) tylko się logują."""
    global DRYRUN, APP_DIR, LOGS_DIR
    DRYRUN = True
    sandbox = os.path.join(tempfile.gettempdir(), "jf_setup_sandbox")
    APP_DIR = os.path.join(sandbox, "Program Files", "Jellyfish Parental Controls")
    LOGS_DIR = os.path.join(sandbox, "Program Files", "Jellyfish Parental Controls Logs")


if DRYRUN:
    enable_dryrun()

LOG_PATH = os.path.join(tempfile.gettempdir(), "JellyfishSetup.log")


def log(msg: str):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, rel)


PAYLOAD_NAME = "payload.zip"
PAYLOAD_DIGEST_NAME = "payload.sha256"


def _payload_search_dirs():
    """Foldery, gdzie szukamy payload.zip / payload.sha256 (w kolejnosci).

    Instalator jest jednym plikiem: payload.zip (i jego skrot) sa wbudowane
    w exe i rozpakowywane przez PyInstaller do _MEIPASS. Kolejne foldery to
    awaryjne polozenie obok exe / w katalogu projektu (dev, ewentualne
    wydanie z payloadem obok).
    """
    dirs = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(meipass)
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    here = os.path.dirname(os.path.abspath(__file__))
    dirs.extend((here, os.path.dirname(here)))
    seen = set()
    unique = []
    for d in dirs:
        key = os.path.normcase(os.path.abspath(d))
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def find_payload() -> str:
    """Zwraca sciezke do payload.zip (obok instalatora / w katalogu projektu).

    Gdy pliku nigdzie nie ma, zwraca preferowana sciezke obok instalatora,
    zeby komunikat bledu wskazywal wlasciwe miejsce."""
    dirs = _payload_search_dirs()
    for base in dirs:
        candidate = os.path.join(base, PAYLOAD_NAME)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(dirs[0], PAYLOAD_NAME)


def expected_payload_digest():
    """Skrot SHA-256 payload.zip wbudowany w instalator (albo None w dev)."""
    for base in _payload_search_dirs():
        candidate = os.path.join(base, PAYLOAD_DIGEST_NAME)
        if not os.path.isfile(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as digest_file:
                value = digest_file.read().strip().split()[0].lower()
        except (OSError, IndexError):
            return None
        if len(value) == 64 and all(c in "0123456789abcdef" for c in value):
            return value
        return None
    return None


def verify_payload_digest(zip_path: str) -> bool:
    """Sprawdza, czy payload.zip zgadza sie z wbudowanym skrotem SHA-256.

    Zwraca False, gdy w danej kompilacji nie ma skrotu (np. uruchomienie
    prosto ze zrodel bez make_payload.py); przy niezgodnosci rzuca
    ValueError, zeby instalator nie rozpakowal uszkodzonego/podmienionego
    archiwum."""
    expected = expected_payload_digest()
    if not expected:
        return False
    digest = hashlib.sha256()
    with open(zip_path, "rb") as payload_file:
        for chunk in iter(lambda: payload_file.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest().lower() != expected:
        raise ValueError(
            "payload.zip is damaged or does not match this installer "
            "(SHA-256 mismatch)"
        )
    return True


def app_version() -> str:
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from version import APP_VERSION
        return APP_VERSION
    except Exception:
        return "1.2.6"


# ------------------------------------------------------------------ system --

def is_admin() -> bool:
    if DRYRUN:
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_64bit_ok() -> bool:
    if DRYRUN:
        return True
    return sys.maxsize > 2 ** 32


def run(cmd, timeout=120) -> int:
    """Uruchamia polecenie bez okna konsoli; zwraca kod wyjścia (-1 przy błędzie)."""
    log("RUN " + " ".join(str(c) for c in cmd))
    if DRYRUN:
        time.sleep(0.25)
        return 0
    try:
        flags = 0x08000000  # CREATE_NO_WINDOW
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)
        if r.returncode != 0:
            log(f"  -> rc={r.returncode} {r.stderr[-300:]!r}")
        return r.returncode
    except Exception as e:
        log(f"  -> EXC {e}")
        return -1


def _sys32(name: str) -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)


# -------------------------------------------------------------- operations --

def kill_installed_electron():
    """Zabija electron.exe uruchomiony z zainstalowanego folderu.

    Panel, konfigurator i ekran blokady to osobne procesy Electrona. Trzymają
    one otwarte DLL-e z electron\\runtime\\ (m.in. d3dcompiler_47.dll), więc
    podmiana plików przy aktualizacji kończyła się błędem
    „[WinError 5] Odmowa dostępu: ...\\electron\\runtime\\d3dcompiler_47.dll”.
    Filtr po ścieżce jest ważny: NIE ruszamy innych aplikacji Electrona
    (VS Code, Discord itd.), które mają własne electron.exe.
    """
    if DRYRUN:
        log("kill electron.exe z folderu instalacji (dry-run)")
        return
    ps = _sys32(os.path.join("WindowsPowerShell", "v1.0", "powershell.exe"))
    script = (
        "$p = Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" | "
        "Where-Object { $_.ExecutablePath -like '*Jellyfish Parental Controls*' }; "
        "foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    run([ps, "-NoProfile", "-NonInteractive", "-Command", script], timeout=60)
    time.sleep(0.8)


def kill_processes():
    for p in PROCESSES:
        run([_sys32("taskkill.exe"), "/IM", p, "/F"])
    kill_installed_electron()


def delete_tasks():
    for t in TASKS:
        run([_sys32("schtasks.exe"), "/Delete", "/TN", t, "/F"])


def force_delete_tree(path: str):
    """takeown -> icacls /reset -> rmdir. Folder bywa zablokowany (Deny) przez
    folder_protect.py, więc zwykłe kasowanie by się po cichu nie udało."""
    if not os.path.isdir(path):
        return
    if DRYRUN:
        run(["takeown", path])
        shutil.rmtree(path, ignore_errors=True)
        return
    run([_sys32("takeown.exe"), "/F", path, "/R", "/D", "Y"])
    run([_sys32("icacls.exe"), path, "/reset", "/T", "/C"])
    run([os.environ.get("ComSpec", _sys32("cmd.exe")), "/C", "rmdir", "/S", "/Q", path])
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def previous_install_detected() -> bool:
    return os.path.isfile(os.path.join(APP_DIR, UNINSTALL_EXE)) or \
        os.path.isfile(os.path.join(APP_DIR, APP_EXE))


def configuration_detected() -> bool:
    """Czy istnieje wczesniejsza konfiguracja programu (polaczenie z baza,
    przypisania kont Windows, PIN rodzica, ustawienia)? Aktualizacja i tak
    zachowuje te pliki, wiec nie ma powodu pokazywac ponownie ekranow
    pierwszego uruchomienia (zgody + folder docelowy)."""
    config_dir = os.path.join(APP_DIR, "config")
    for name in ("firebase.json", "global_settings.json",
                 "accounts.json", "settings.json"):
        if os.path.isfile(os.path.join(config_dir, name)):
            return True
    return False


def cleanup_previous(preserve_data: bool = False):
    delete_tasks()
    if not preserve_data:
        force_delete_tree(APP_DIR)
        return

    if not os.path.isdir(APP_DIR):
        return

    preserved_dirs = {"config", "data", "assets"}
    for entry in os.scandir(APP_DIR):
        if entry.name.casefold() in preserved_dirs:
            continue
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.remove(entry.path)


def _payload_entry_target(dest: str, filename: str):
    dest_abs = os.path.abspath(dest)
    normalized = filename.replace("\\", "/")
    if normalized.startswith("/") or "\x00" in normalized:
        raise ValueError(f"Invalid payload path: {filename!r}")

    parts = normalized.rstrip("/").split("/")
    if not parts or any(part in ("", ".", "..") or ":" in part for part in parts):
        raise ValueError(f"Invalid payload path: {filename!r}")

    target = os.path.abspath(os.path.join(dest_abs, *parts))
    try:
        common = os.path.commonpath((dest_abs, target))
    except ValueError as exc:
        raise ValueError(f"Payload path escapes destination: {filename!r}") from exc
    if os.path.normcase(common) != os.path.normcase(dest_abs):
        raise ValueError(f"Payload path escapes destination: {filename!r}")
    return target, parts


def validate_payload_archive(zip_path: str, dest: str = None):
    dest = dest or APP_DIR
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if not infos:
            raise ValueError("The application payload is empty")
        for info in infos:
            _payload_entry_target(dest, info.filename)


def extract_payload(zip_path: str, dest: str, progress, preserve_user_data: bool = False):
    """Rozpakowuje payload.zip do dest; progress(fraction 0..1, current_name)."""
    validate_payload_archive(zip_path, dest)
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        total = sum(i.file_size for i in infos) or 1
        done = 0
        os.makedirs(dest, exist_ok=True)
        for info in infos:
            target, parts = _payload_entry_target(dest, info.filename)
            if preserve_user_data and parts[0].casefold() in {"config", "data"}:
                done += info.file_size
                progress(min(1.0, done / total), os.path.basename(info.filename))
                continue
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            if preserve_user_data and parts[0].casefold() == "assets" and \
                    os.path.isfile(target):
                done += info.file_size
                progress(min(1.0, done / total), os.path.basename(info.filename))
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            last_err = None
            # 10 prób: plik bywa chwilę zajęty przez dogaszający się proces
            # (np. electron.exe zwolniony przez kill_processes).
            for attempt in range(10):
                try:
                    with z.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 256)
                    last_err = None
                    break
                except PermissionError as e:
                    last_err = e
                    if attempt == 0:
                        # jedna dodatkowa próba ubicia Electrona z instalacji,
                        # jeśli pierwszy kill nie zdążył
                        kill_installed_electron()
                    time.sleep(0.8 + 0.2 * attempt)
            if last_err:
                raise last_err
            done += info.file_size
            progress(min(1.0, done / total), os.path.basename(info.filename))
    progress(1.0, "")


def create_tasks():
    exe = os.path.join(APP_DIR, WATCHDOG_EXE)
    schtasks = _sys32("schtasks.exe")
    # Dwa niezależne wyzwalacze (patrz komentarz w dawnym installer.iss):
    # onstart = zimny start/restart; onlogon = zabezpieczenie na Szybki start.
    for name, sc in (("JellyfishPCWatchdog", "onstart"), ("JellyfishPCWatchdogLogon", "onlogon")):
        rc = run([schtasks, "/create", "/tn", name, "/tr", f'"{exe}"', "/sc", sc,
                  "/ru", "SYSTEM", "/rl", "HIGHEST", "/f"])
        if rc != 0:
            raise RuntimeError(f"schtasks /create {name} failed (rc={rc})")


def secure_installation_tree():
    """Lock installed code and data to SYSTEM and Administrators."""
    if DRYRUN:
        log("secure_installation_tree (dry-run)")
        return
    if not os.path.isdir(APP_DIR):
        raise RuntimeError(f"Installation directory is missing: {APP_DIR}")

    icacls = _sys32("icacls.exe")
    commands = (
        [icacls, APP_DIR, "/reset", "/T", "/C"],
        # Restrict the root and let the explicit inheritable ACEs flow to
        # children. Recursively disabling inheritance leaves child files
        # without an executable ACE in some Windows environments.
        [icacls, APP_DIR, "/inheritance:r", "/grant:r",
         "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
    )
    for command in commands:
        rc = run(command)
        if rc != 0:
            raise RuntimeError(
                f"Could not secure the installation tree at {APP_DIR} "
                f"(icacls rc={rc}); refusing to register SYSTEM tasks")


def start_watchdog():
    rc = run([_sys32("schtasks.exe"), "/run", "/tn", "JellyfishPCWatchdog"])
    if rc != 0:
        raise RuntimeError(
            f"Could not start the Jellyfish watchdog task (schtasks rc={rc})")


def _dir_size_kb(path: str) -> int:
    total = 0
    for root, _d, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return max(1, total // 1024)


def register_uninstall():
    if DRYRUN:
        log("register_uninstall (dry-run)")
        return
    try:
        import winreg
        view = winreg.KEY_WOW64_64KEY
        for k in OLD_INNO_KEYS:
            for v in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, k, v, 0)
                except OSError:
                    pass
        uninst = os.path.join(APP_DIR, UNINSTALL_EXE)
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY, 0,
                                winreg.KEY_WRITE | view) as key:
            def s(n, v): winreg.SetValueEx(key, n, 0, winreg.REG_SZ, v)
            def d(n, v): winreg.SetValueEx(key, n, 0, winreg.REG_DWORD, v)
            s("DisplayName", APP_NAME)
            s("DisplayVersion", app_version())
            s("Publisher", "Jellyfish")
            s("InstallLocation", APP_DIR)
            s("DisplayIcon", os.path.join(APP_DIR, APP_EXE))
            s("UninstallString", f'"{uninst}"')
            s("QuietUninstallString", f'"{uninst}" --silent')
            d("NoModify", 1)
            d("NoRepair", 1)
            d("EstimatedSize", _dir_size_kb(APP_DIR))
    except Exception as e:
        log(f"register_uninstall failed: {e}")


def unregister_uninstall():
    if DRYRUN:
        return
    try:
        import winreg
        for k in (UNINSTALL_KEY,) + OLD_INNO_KEYS:
            for v in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, k, v, 0)
                except OSError:
                    pass
    except Exception as e:
        log(f"unregister_uninstall failed: {e}")


# ------------------------------------------------------------- sequences ----
# Każda sekwencja to lista (klucz_napisu, funkcja(progress_cb)).  progress_cb(frac)
# raportuje postęp wewnątrz kroku (0..1).

def install_steps(payload_zip: str, preserve_data: bool = False):
    # Najpierw zgodność z wbudowanym skrótem SHA-256 (uszkodzony/podmieniony
    # payload.zip nie może zostać rozpakowany), potem struktura archiwum.
    verify_payload_digest(payload_zip)
    validate_payload_archive(payload_zip, APP_DIR)

    def s_kill(_p):
        kill_processes()

    def s_clean(_p):
        cleanup_previous(preserve_data=preserve_data)

    def s_copy(p):
        extract_payload(payload_zip, APP_DIR, lambda f, n: p(f),
                        preserve_user_data=preserve_data)

    def s_protect(_p):
        secure_installation_tree()
        create_tasks()
        register_uninstall()

    def s_start(_p):
        start_watchdog()
        time.sleep(0.6 if not DRYRUN else 0.3)

    return [
        ("s_kill", 0.08, s_kill),
        ("s_clean", 0.14, s_clean),
        ("s_copy", 0.58, s_copy),
        ("s_protect", 0.12, s_protect),
        ("s_start", 0.08, s_start),
    ]


def schedule_self_update_cleanup():
    if DRYRUN or not getattr(sys, "frozen", False):
        return

    executable = os.path.abspath(sys.executable)
    if os.path.normcase(os.path.dirname(executable)) != os.path.normcase(UPDATE_DIR):
        raise RuntimeError("Self-update cleanup refused outside the protected update directory")

    marker = os.path.join(UPDATE_DIR, UPDATE_MARKER_NAME)
    command = (
        f'ping -n 4 127.0.0.1 >nul & '
        f'del /f /q "{executable}" & del /f /q "{marker}"'
    )
    subprocess.Popen([os.environ.get("ComSpec", _sys32("cmd.exe")), "/C", command],
                     creationflags=0x08000000, close_fds=True)


def uninstall_steps():
    def u_stop(_p):
        kill_processes()

    def u_tasks(_p):
        delete_tasks()

    def u_files(_p):
        force_delete_tree(APP_DIR)
        force_delete_tree(LOGS_DIR)

    def u_reg(_p):
        unregister_uninstall()
        time.sleep(0.3)

    return [
        ("us_stop", 0.2, u_stop),
        ("us_tasks", 0.2, u_tasks),
        ("us_files", 0.5, u_files),
        ("us_reg", 0.1, u_reg),
    ]


def relaunch_uninstaller_from_temp(extra_args=()):
    """Deinstalator nie może skasować własnego pliku .exe leżącego w folderze,
    który właśnie usuwa - kopiujemy go do %TEMP% i uruchamiamy stamtąd."""
    exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])
    # Losowy PODKATALOG zamiast przewidywalnej nazwy w %TEMP%: kopia jest
    # uruchamiana z uprawnieniami administratora, a %TEMP% jest zapisywalny
    # przez zwykłe konto - nie chcemy, żeby dało się podstawić tam plik.
    tmp_dir = tempfile.mkdtemp(prefix="jf_unins_")
    tmp = os.path.join(tmp_dir, "uninstaller.exe")
    shutil.copy2(exe, tmp)
    args = [tmp, "--from-temp", *extra_args]
    subprocess.Popen(args, close_fds=True)


def schedule_self_delete():
    """Po zamknięciu okna kasuje tymczasową kopię deinstalatora."""
    if DRYRUN or not getattr(sys, "frozen", False):
        return
    me = sys.executable
    cmd = f'ping -n 4 127.0.0.1 >nul & del /f /q "{me}"'
    subprocess.Popen([os.environ.get("ComSpec", "cmd.exe"), "/C", cmd],
                     creationflags=0x08000000, close_fds=True)
