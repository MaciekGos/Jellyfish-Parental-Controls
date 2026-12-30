"""Logika instalatora/deinstalatora Jellyfish (bez GUI).

To jest 1:1 przeniesienie tego, co robił installer.iss:
  * zabicie procesów JellyfishPC / Watchdog / Broker,
  * usunięcie starych zadań Harmonogramu,
  * takeown + icacls /reset + rmdir starego folderu (jest zablokowany przez
    folder_protect.py),
  * skopiowanie plików do C:\\Program Files\\Jellyfish Parental Controls
    (DOKŁADNIE ta ścieżka, bo tak ma zahardkodowany paths.DATA_ROOT; ten
    proces jest 64-bitowy, więc nie ma przekierowania WOW64),
  * dwa zadania Harmonogramu SYSTEM/HIGHEST: onstart + onlogon,
  * natychmiastowy start Watchdoga,
  * wpis w "Aplikacje i funkcje" + deinstalator (unins000.exe).

Tryb próbny (JF_SETUP_DRYRUN=1 albo system inny niż Windows) niczego nie
rusza w systemie - tylko symuluje kroki, żeby można było testować GUI.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

APP_NAME = "Jellyfish Parental Controls"
APP_DIR = r"C:\Program Files\Jellyfish Parental Controls"
LOGS_DIR = r"C:\Program Files\Jellyfish Parental Controls Logs"
UNINSTALL_EXE = "unins000.exe"
APP_EXE = "JellyfishPC.exe"
WATCHDOG_EXE = "JellyfishPCWatchdog.exe"
# KOLEJNOŚĆ MA ZNACZENIE: najpierw Watchdog (to on podnosi resztę), potem broker, na końcu aplikacja.
PROCESSES = ("JellyfishPCWatchdog.exe", "JellyfishPCBroker.exe", "JellyfishPC.exe")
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

def kill_processes():
    """Zatrzymuje WSZYSTKO tak, żeby nic się samo nie podniosło.
    1) kasujemy zadania Harmonogramu (nic nie wystartuje Watchdoga od nowa),
    2) zabijamy w kolejności Watchdog -> broker -> aplikacja (Watchdog pilnuje
       pozostałych i inaczej odpalałby je z powrotem),
    3) powtarzamy 3 razy z przerwą - łapie proces, który zdążył wystartować."""
    delete_tasks()
    for _ in range(3):
        for p in PROCESSES:
            run([_sys32("taskkill.exe"), "/IM", p, "/F", "/T"])
        time.sleep(0.5 if not DRYRUN else 0.05)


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


def cleanup_previous():
    delete_tasks()
    force_delete_tree(APP_DIR)


def extract_payload(zip_path: str, dest: str, progress):
    """Rozpakowuje payload.zip do dest; progress(fraction 0..1, current_name)."""
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        total = sum(i.file_size for i in infos) or 1
        done = 0
        os.makedirs(dest, exist_ok=True)
        for info in infos:
            target = os.path.normpath(os.path.join(dest, info.filename))
            if not target.startswith(os.path.normpath(dest)):
                continue  # zabezpieczenie przed ../
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            last_err = None
            for attempt in range(5):
                try:
                    with z.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 256)
                    last_err = None
                    break
                except PermissionError as e:
                    last_err = e
                    time.sleep(0.6)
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


def start_watchdog():
    run([_sys32("schtasks.exe"), "/run", "/tn", "JellyfishPCWatchdog"])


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

def install_steps(payload_zip: str):
    def s_kill(_p):
        kill_processes()

    def s_clean(_p):
        cleanup_previous()

    def s_copy(p):
        extract_payload(payload_zip, APP_DIR, lambda f, n: p(f))

    def s_protect(_p):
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
    tmp = os.path.join(tempfile.gettempdir(), f"jf_unins_{os.getpid()}.exe")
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
