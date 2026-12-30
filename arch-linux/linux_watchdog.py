#!/usr/bin/env python3
"""linux_watchdog.py - rootowy watchdog JellyfishPC dla Linuksa.

To NIE jest port Windowsowego Watchdoga 1:1 (SYSTEM + WTS + token sesji).
To jego linuxowy odpowiednik:

  * działa jako root (systemd service jellyfishpc-watchdog.service),
  * znajduje aktywne sesje graficzne przez loginctl,
  * pilnuje, żeby dla każdego dozwolonego użytkownika działała aplikacja,
  * najpierw próbuje uruchomić user service `jellyfishpc.service`
    (`systemctl --user --machine=user@.host start ...`),
  * jeśli user service jest zablokowany/maskowany albo nie wstaje, uruchamia
    `/usr/bin/jellyfishpc` bezpośrednio jako użytkownika sesji,
  * restartuje po zabiciu przez użytkownika - dopóki rootowy watchdog żyje,
  * na KDE Plasma 6/Waylandzie startuje bezpośrednio z env sesji (XWayland),
    czeka na plasmashell i wymusza backend AppIndicator/StatusNotifierItem.

Czego nadal nie ma:
  * ACL chroniącego cały folder danych przed dzieckiem (dane są w HOME
    użytkownika i należą do niego),
  * gwarancji dla czystego Waylanda bez XWaylandu (Tk wymaga DISPLAY),
  * nieśmiertelności procesu GUI: dziecko może zabić własny proces, ale
    rootowy watchdog uruchomi go ponownie. Może też zabić swój user manager;
    wtedy watchdog użyje bezpośredniego startu.

Konfiguracja (opcjonalna): /etc/jellyfishpc/watchdog.conf
    USERS=ala bob
    RETRY_SECONDS=8
    TICK_SECONDS=1
    WAYLAND=1
"""

import argparse
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import time

APP = os.environ.get("JELLYFISHPC_APP") or "/usr/share/jellyfishpc/main.py"
LAUNCHER = os.environ.get("JELLYFISHPC_LAUNCHER") or "/usr/bin/jellyfishpc"
SERVICE = "jellyfishpc.service"
CONFIG = "/etc/jellyfishpc/watchdog.conf"
SHARED_ROOT = os.environ.get("JELLYFISHPC_SHARED_ROOT") or "/var/lib/jellyfishpc"
HEARTBEAT_MAX_AGE_S = 45.0
STARTUP_GRACE_S = 60.0
COMPOSITOR_NAMES = (
    "wayfire", "kwin_wayland", "plasmashell", "gnome-shell", "sway",
    "weston", "xfwm4", "mutter", "openbox", "labwc",
)

EXCLUDED_USERS = {
    "gdm", "sddm", "lightdm", "lxdm", "slim", "greeter",
}
EXCLUDED_PREFIXES = ("gdm-", "sddm-", "lightdm-", "greeter-")
SESSION_ENV_KEYS = (
    "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE",
    "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_DESKTOP",
)


def log(message: str) -> None:
    print(f"[jellyfishpc-watchdog] {message}", flush=True)


def _run(args, timeout=8):
    try:
        return subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=timeout,
        )
    except Exception as exc:
        log(f"nie udało się uruchomić {args[0]}: {exc}")
        return None


def load_config():
    users = set()
    retry = 8.0
    tick = 1.0
    wayland = True
    try:
        with open(CONFIG, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.split("#", 1)[0].strip()
                if not line or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().upper()
                value = value.strip()
                if key == "USERS":
                    users = {
                        part for part in re.split(r"[\s,]+", value) if part
                    }
                elif key == "RETRY_SECONDS":
                    retry = max(1.0, float(value))
                elif key == "TICK_SECONDS":
                    tick = max(0.5, float(value))
                elif key == "WAYLAND":
                    wayland = value.lower() not in ("0", "false", "no", "off")
    except FileNotFoundError:
        pass
    except Exception as exc:
        log(f"błąd konfiguracji {CONFIG}: {exc}; używam domyślnych")
    return users, retry, tick, wayland


def _show_session(session_id: str):
    result = _run([
        "loginctl", "show-session", session_id,
        "-p", "Active", "-p", "Type", "-p", "State", "-p", "User",
        "-p", "Display", "-p", "Leader",
    ])
    if result is None or result.returncode != 0:
        return {}
    props = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key.strip()] = value.strip()
    return props


def get_sessions():
    """Aktywne sesje graficzne, jedna na użytkownika."""
    result = _run(["loginctl", "list-sessions", "--no-legend"])
    if result is None or result.returncode != 0:
        return []
    by_uid = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        session_id = parts[0]
        # systemd 256+ nadaje sesjom identyfikatory typu `c3` (nie tylko
        # cyfry). Wcześniejszy warunek `session_id.isdigit()` odrzucał
        # WSZYSTKIE sesje na nowym systemd - watchdog nie widział żadnej
        # sesji graficznej i nigdy nie uruchamiał aplikacji, co wyglądało
        # dokładnie jak „aplikacja nie bootuje z systemem”.
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", session_id):
            continue
        uid = int(parts[1])
        props = _show_session(session_id)
        if props.get("Active") == "no":
            continue
        if props.get("State") and props.get("State") != "active":
            continue
        session_type = (props.get("Type") or "").lower()
        if session_type not in ("x11", "wayland"):
            continue
        display = props.get("Display") or ""
        try:
            leader = int(props.get("Leader") or 0)
        except ValueError:
            leader = 0
        item = {
            "sid": session_id, "uid": uid, "type": session_type,
            "display": display, "leader": leader,
        }
        old = by_uid.get(uid)
        # Preferuj sesję, która ma DISPLAY (X11/XWayland).
        if old is None or (not old.get("display") and display):
            by_uid[uid] = item
    return list(by_uid.values())


def _user_info(uid: int):
    try:
        return pwd.getpwuid(uid)
    except KeyError:
        return None


def _user_allowed(info, filter_users, wayland: bool, session_type: str):
    if info is None or info.pw_uid < 1000 or info.pw_uid >= 60000:
        return False
    name = info.pw_name
    if not name or name in EXCLUDED_USERS or name.startswith(EXCLUDED_PREFIXES):
        return False
    shell = (info.pw_shell or "").lower()
    if shell.endswith(("/nologin", "/false")):
        return False
    if filter_users and name not in filter_users:
        return False
    if session_type == "wayland" and not wayland:
        return False
    return True


def _read_proc_env(pid: int):
    try:
        raw = open(f"/proc/{pid}/environ", "rb").read()
    except Exception:
        return {}
    env = {}
    for item in raw.split(b"\0"):
        if b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        key = key.decode("utf-8", "replace")
        if key in SESSION_ENV_KEYS:
            env[key] = value.decode("utf-8", "replace")
    return env


def _valid_display(display: str) -> bool:
    """DISPLAY X11/XWayland w formacie :N[.S] z istniejącym gniazdem."""
    if not isinstance(display, str):
        return False
    m = re.match(r"^:(\d+)(?:\.\d+)?$", display.strip())
    if not m:
        return False
    try:
        st = os.stat(f"/tmp/.X11-unix/X{m.group(1)}")
        return stat.S_ISSOCK(st.st_mode)
    except OSError:
        return False


def _read_session_env(session):
    """Odczytaj env sesji, także gdy leaderem jest sddm-helper.

    Dla Waylanda loginctl nie zwraca DISPLAY, a leaderem sesji jest proces
    SDDM bez środowiska XWaylandu. Wtedy szukamy procesu kompozytora
    należącego do tej samej sesji (np. wayfire/kwin_wayland/plasmashell),
    który ma DISPLAY=:N. NIE bierzemy env z dowolnego procesu użytkownika -
    dziecko mogło by podstawić fałszywy DISPLAY (np. własny Xvfb), żeby
    aplikacja i ekran blokady pojawiły się poza prawdziwym pulpitem.
    """
    env = {}
    leader = session.get("leader") or 0
    if leader > 0:
        env = _read_proc_env(leader)
    if _valid_display(env.get("DISPLAY", "")):
        return env

    sid = str(session.get("sid") or "")
    uid = session.get("uid")
    try:
        entries = os.listdir("/proc")
    except OSError:
        return env
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open(f"/proc/{pid}/status", "r", encoding="utf-8") as handle:
                owner = None
                for line in handle:
                    if line.startswith("Uid:"):
                        owner = int(line.split()[1])
                        break
            if owner != uid:
                continue
        except Exception:
            continue
        exe = os.path.basename(_proc_exe(pid)).lower()
        if not any(exe.startswith(name) for name in COMPOSITOR_NAMES):
            continue
        candidate = _read_proc_env(pid)
        if not _valid_display(candidate.get("DISPLAY", "")):
            continue
        if sid and candidate.get("XDG_SESSION_ID") not in (None, "", sid):
            continue
        candidate.update({k: v for k, v in env.items() if k not in candidate})
        return candidate
    return env


def _read_proc_args(pid: int):
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
    except OSError:
        return []
    return [p.decode("utf-8", "replace")
            for p in raw.split(b"\0") if p]


def _proc_uid(pid: int):
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("Uid:"):
                    return int(line.split()[1])
    except Exception:
        return None
    return None


def _proc_exe(pid: int) -> str:
    try:
        return os.path.realpath(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return ""


def _proc_arg_path(pid: int, arg: str) -> str:
    arg = (arg or "").strip('"')
    if not arg:
        return ""
    if not os.path.isabs(arg):
        try:
            arg = os.path.join(os.readlink(f"/proc/{pid}/cwd"), arg)
        except OSError:
            pass
    return os.path.realpath(arg)


def _proc_stat(pid: int):
    """-> (state, zacznie_ticks) z /proc/<pid>/stat albo None."""
    try:
        raw = open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    end = raw.rfind(")")
    if end < 0:
        return None
    rest = raw[end + 2:].split()
    if len(rest) < 20:
        return None
    state = rest[0]
    try:
        starttime = int(rest[19])
    except ValueError:
        starttime = 0
    return state, starttime


def _proc_age(pid: int):
    st = _proc_stat(pid)
    if st is None:
        return None
    try:
        uptime = float(open("/proc/uptime", "r", encoding="utf-8").read().split()[0])
        hz = os.sysconf("SC_CLK_TCK")
        age = uptime - (st[1] / float(hz))
        return max(0.0, age)
    except Exception:
        return None


def _heartbeat_fresh(uid: int, pid: int) -> bool:
    """Czy broker dostał niedawno heartbeat od procesu `pid` użytkownika uid?"""
    path = os.path.join(SHARED_ROOT, "runtime", f"heartbeat-linux-{uid}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        ts = float(data.get("ts") or 0.0)
        hb_pid = int(data.get("pid") or 0)
    except Exception:
        return False
    if hb_pid and hb_pid != pid:
        return False
    return (time.time() - ts) <= HEARTBEAT_MAX_AGE_S


def _python_script_arg(pid: int, args):
    """Zwraca realpath skryptu z argv Pythona albo None (odrzuca -c/-m).

    Obsługuje tylko bezpieczną, znaną listę flag interpretera (bez wartości
    lub z wartością) - nieznana opcja kończy sprawdzanie, żeby nie dało się
    ukryć `-c`/`-m` za inną flagą.
    """
    value_flags = ("-W", "-X")
    simple_chars = set("uBObEsSIqv")
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if not a.startswith("-") or a == "-":
            break
        if a in ("-c", "-m"):
            return None
        if a in value_flags:
            i += 2
            continue
        if a.startswith("-W") or a.startswith("-X"):
            i += 1
            continue
        if a.startswith("--"):
            if a == "--check-hash-based-pycs":
                i += 2
                continue
            return None
        if len(a) > 1 and all(ch in simple_chars for ch in a[1:]):
            i += 1
            continue
        return None
    if i >= len(args):
        return None
    return _proc_arg_path(pid, args[i])


def _app_processes(uid: int):
    """Lista procesów NAPRAWDĘ wykonujących APP jako użytkownik uid.

    Wymagamy:
      * procesu tego samego użytkownika,
      * interpretera Python (realpath exe),
      * DOKŁADNEJ ścieżki APP jako PIERWSZEGO argumentu skryptu Pythona
        (nie dowolnego podciągu w dowolnym argumencie),
      * braku `-c`/`-m` (żeby nie wykonywano innego kodu z tą ścieżką).
    """
    expected_app = os.path.realpath(APP) if APP else ""
    if not expected_app:
        return []
    out = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            args = _read_proc_args(pid)
        except OSError:
            continue
        if not args:
            continue
        if any((a or "").endswith("linux_watchdog.py") for a in args):
            continue
        exe = _proc_exe(pid)
        if not exe:
            continue
        exe_name = os.path.basename(exe).lower()
        if exe_name == "jellyfishpc-watchdog":
            continue
        if not exe_name.startswith("python"):
            continue
        script = _python_script_arg(pid, args)
        if not script or script != expected_app:
            continue
        if _proc_uid(pid) != uid:
            continue
        st = _proc_stat(pid)
        if st is None:
            continue
        state = st[0]
        out.append({
            "pid": pid,
            "state": state,
            "age": _proc_age(pid),
        })
    return out


def _app_running(uid: int, expected_display: str = None) -> bool:
    """Czy w tej sesji naprawdę działa zdrowa aplikacja JellyfishPC?

    Poza poprawnym argv sprawdzamy też:
      * DISPLAY procesu musi być tym samym ekranem, co sesja graficzna -
        dziecko nie może uruchomić prawdziwego main.py na własnym Xvfb,
        żeby watchdog uznał aplikację za działającą poza prawdziwym pulpitem,
      * stan procesu - `T`/`t` (SIGSTOP/ptrace) lub zombie nie liczy się;
        zatrzymany proces dostaje SIGCONT, a jeśli to nie pomoże - SIGKILL,
      * świeży heartbeat z brokera (aplikacja pisze go co ~15 s, także przy
        pauzie) - zawieszona aplikacja bez heartbeatu jest ubijana, żeby
        zwolnić lock single-instance i dać się uruchomić od nowa,
      * krótki okres łaski dla świeżo startującego procesu (zanim broker
        zdąży zapisać pierwszy heartbeat).
    """
    procs = _app_processes(uid)
    if not procs:
        return False
    for proc in procs:
        pid = proc["pid"]
        state = proc["state"]
        if state in ("Z", "X", "x"):
            continue
        if expected_display:
            penv = _read_proc_env(pid)
            pdisplay = penv.get("DISPLAY", "")
            if not _valid_display(pdisplay) or pdisplay != expected_display:
                log(f"proces aplikacji PID {pid} na innym DISPLAY={pdisplay!r} "
                    f"(oczekiwano {expected_display!r}) - ubijam")
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                continue
            runtime = penv.get("XDG_RUNTIME_DIR") or ""
            if runtime and os.path.realpath(runtime) != f"/run/user/{uid}":
                log(f"proces aplikacji PID {pid} z innym XDG_RUNTIME_DIR={runtime!r} - ubijam")
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                continue
        if state in ("T", "t"):
            log(f"proces aplikacji PID {pid} zatrzymany (stan {state}) - wznawiam")
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass
            time.sleep(0.05)
            st = _proc_stat(pid)
            if st is None or st[0] in ("T", "t", "Z", "X", "x"):
                log(f"proces aplikacji PID {pid} nadal zatrzymany - ubijam")
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                continue
        age = proc.get("age")
        if _heartbeat_fresh(uid, pid):
            return True
        if age is not None and age < STARTUP_GRACE_S:
            # Świeżo uruchomiona aplikacja - daj jej chwilę na heartbeat.
            return True
        # Proces żyje, ale nie daje znaku życia (zawieszony/podmieniony).
        log(f"proces aplikacji PID {pid} bez świeżego heartbeatu (wiek={age}) - ubijam")
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return False


def _open_path_nofollow(parts):
    """Otwiera katalog idąc od `/` bez podążania za symlinkami. -> fd | None."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open("/", flags)
    except OSError:
        return None
    for part in parts:
        if not part:
            continue
        try:
            nfd = os.open(part, flags, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nfd
    return fd


def _remove_entry_at(dir_fd: int, name: str) -> bool:
    """Usuwa wpis z katalogu dir_fd bez podążania za symlinkami (bezpiecznie
    względem podmiany na symlink w katalogu należącym do dziecka)."""
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    if stat.S_ISDIR(st.st_mode):
        try:
            sub = os.open(
                name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=dir_fd,
            )
        except OSError:
            return False
        changed = False
        try:
            for child in os.listdir(sub):
                changed = _remove_entry_at(sub, child) or changed
        except OSError:
            pass
        finally:
            os.close(sub)
        try:
            os.rmdir(name, dir_fd=dir_fd)
            changed = True
        except OSError:
            pass
        return changed
    try:
        os.unlink(name, dir_fd=dir_fd)
        return True
    except OSError:
        return False


def _cleanup_user_persistence(info) -> bool:
    """Usuwa sabotaż trwałości w katalogu użytkownika:

      * `~/.config/systemd/user/jellyfishpc.service` (np. symlink maski
        z `systemctl --user mask` albo pełny override),
      * `~/.config/systemd/user/jellyfishpc.service.d/` (drop-in override
        np. `ExecStart=/bin/true` - `unmask` ich nie usuwa),
      * to samo w runtime user managera `/run/user/<uid>/systemd/user/`,
      * `~/.config/autostart/jellyfishpc.desktop` (np. `Hidden=true`),
      * stary wpis `~/.local/share/applications/jellyfishpc.desktop`.

    Wszystko przez dirfd + O_NOFOLLOW, żeby dziecko nie mogło podmienić
    katalogu na symlink i skłonić roota do usunięcia czegoś poza HOME.
    """
    home_parts = [p for p in info.pw_dir.strip("/").split("/") if p]
    targets = (
        (home_parts + [".config", "systemd", "user"],
         ("jellyfishpc.service", "jellyfishpc.service.d")),
        (["run", "user", str(info.pw_uid), "systemd", "user"],
         ("jellyfishpc.service", "jellyfishpc.service.d")),
        (home_parts + [".config", "autostart"], ("jellyfishpc.desktop",)),
        (home_parts + [".local", "share", "applications"],
         ("jellyfishpc.desktop",)),
    )
    changed = False
    for parts, names in targets:
        fd = _open_path_nofollow(parts)
        if fd is None:
            continue
        try:
            for name in names:
                if _remove_entry_at(fd, name):
                    changed = True
                    log(f"{info.pw_name}: usunięto sabotaż {info.pw_dir}/{'/'.join(parts)}/{name}")
        finally:
            os.close(fd)
    return changed


def _session_display(session) -> str:
    session_env = _read_session_env(session)
    display = session_env.get("DISPLAY") or session.get("display") or ""
    if not _valid_display(display):
        display = _detect_x11_display()
    return display if _valid_display(display) else ""


def _wait_for_app(uid: int, timeout: float = 5.0, expected_display: str = None) -> bool:
    """Poczekaj, aż user service faktycznie podniesie proces.

    Wcześniej watchdog po dwóch próbach startował aplikację bezpośrednio,
    nawet gdy user service dopiero ją uruchamiał. Efektem były dwie
    instancje w tej samej sesji: jedna kończyła się przez single-instance,
    druga startowała, a ikona w zasobniku migała/znikała. Czekanie na
    proces przed awaryjnym startem bezpośrednim usuwa ten wyścig.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        if _app_running(uid, expected_display):
            return True
        time.sleep(0.5)
    return _app_running(uid, expected_display)


def _start_user_service(info) -> bool:
    """Root uruchamia user service przez systemd (jeśli dostępny)."""
    if shutil.which("systemctl") is None:
        return False
    # Upewnij się, że user manager istnieje (po zalogowaniu zwykle już jest).
    _run(["systemctl", "start", f"user@{info.pw_uid}.service"], timeout=8)
    machine = f"{info.pw_name}@.host"
    result = _run([
        "systemctl", "--user", f"--machine={machine}",
        "start", "--no-block", SERVICE,
    ], timeout=10)
    if result is not None and result.returncode == 0:
        return True
    # Dziecko mogło zamaskować unit - root może go odmaskować i spróbować
    # ponownie. To nadal tylko best-effort: dziecko może maskować w kółko.
    _run([
        "systemctl", "--user", f"--machine={machine}",
        "unmask", SERVICE,
    ], timeout=8)
    result = _run([
        "systemctl", "--user", f"--machine={machine}",
        "start", "--no-block", SERVICE,
    ], timeout=10)
    if result is not None and result.returncode != 0 and result.stderr:
        log(f"{info.pw_name}: user service: {result.stderr.strip()[:300]}")
    return result is not None and result.returncode == 0


def _wait_for_desktop_shell(uid: int, timeout: float = 12.0) -> bool:
    """Na Waylandzie poczekaj na plasmashell/kompozytor.

    AppIndicator rejestruje ikonę w StatusNotifierWatcher. Jeśli aplikacja
    wystartuje przed plasmashellem, ikona nie pojawia się w panelu KDE i nie
    ma jej kto później odświeżyć. Krótkie oczekiwanie na powłokę usuwa ten
    wyścig, nadal zostawiając start w kilka sekund.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        try:
            entries = os.listdir("/proc")
        except OSError:
            entries = []
        for entry in entries:
            if not entry.isdigit():
                continue
            base = f"/proc/{entry}"
            try:
                with open(f"{base}/status", "r", encoding="utf-8") as handle:
                    owner = None
                    for line in handle:
                        if line.startswith("Uid:"):
                            owner = int(line.split()[1])
                            break
                if owner != uid:
                    continue
                cmd = open(f"{base}/cmdline", "rb").read().lower()
            except Exception:
                continue
            if any(name in cmd for name in (b"plasmashell", b"gnome-shell", b"ksmserver")):
                return True
        time.sleep(0.5)
    return False


def _find_xauthority(info, session_env) -> str:
    """Znajdź działający plik Xauthority dla X11/XWayland.

    KDE trzyma go w /run/user/<uid>/xauth_XXXX, a nie w ~/.Xauthority.
    Samo DISPLAY nie wystarcza - Tk dostaje wtedy "Authorization required".
    """
    candidates = []
    configured = session_env.get("XAUTHORITY")
    if configured:
        candidates.append(configured)
    runtime_dir = f"/run/user/{info.pw_uid}"
    try:
        for name in sorted(os.listdir(runtime_dir), reverse=True):
            if name.startswith("xauth_"):
                candidates.append(os.path.join(runtime_dir, name))
    except OSError:
        pass
    candidates.append(os.path.join(info.pw_dir, ".Xauthority"))
    for candidate in candidates:
        try:
            if candidate and os.path.isfile(candidate):
                return candidate
        except OSError:
            continue
    return configured or os.path.join(info.pw_dir, ".Xauthority")


def _detect_x11_display() -> str:
    """Znajdź DISPLAY X11/XWayland na podstawie gniazda na dysku.

    Przy starcie z sesji Wayland `loginctl` podaje Display=wayland-0, a env
    sesji nie zawsze ma DISPLAY. Bez tego watchdog odmawiał startu
    bezpośredniego i autostart wyglądał na zepsuty, mimo działającego
    XWaylanda.
    """
    try:
        names = sorted(os.listdir("/tmp/.X11-unix"))
    except OSError:
        return ""
    for name in names:
        if not name.startswith("X"):
            continue
        number = name[1:]
        if not number.isdigit():
            continue
        path = os.path.join("/tmp/.X11-unix", name)
        try:
            if not stat.S_ISSOCK(os.stat(path).st_mode):
                continue
        except OSError:
            continue
        return f":{number}"
    return ""


def _start_direct(info, session) -> bool:
    """Awaryjny start jako użytkownik sesji, bez systemd user service.

    Działa na X11/XWayland, o ile znamy DISPLAY. Na czystym Waylandzie bez
    XWayland Tk i tak nie wystartuje - wtedy logujemy i czekamy.
    """
    if not os.path.exists(APP) and not os.path.exists(LAUNCHER):
        log("brak /usr/share/jellyfishpc/main.py i /usr/bin/jellyfishpc")
        return False
    session_env = _read_session_env(session)
    display = session_env.get("DISPLAY") or session.get("display") or ""
    # loginctl dla Waylanda może zwrócić Display=wayland-0; to nie jest DISPLAY
    # dla Tk. Akceptujemy tylko display X11/XWayland w formacie :N z istniejącym
    # gniazdem (żeby nie przekazać dziecku dowolnego, podstawionego DISPLAY).
    if not _valid_display(display):
        display = _detect_x11_display()
    if not _valid_display(display):
        log(f"{info.pw_name}: brak DISPLAY X11/XWayland - pomijam start bezpośredni")
        return False
    if session.get("type") == "wayland":
        if not _wait_for_desktop_shell(info.pw_uid, timeout=12.0):
            log(f"{info.pw_name}: nie wykryto plasmashell/kompozytora - start mimo to")
        else:
            # Daj StatusNotifierWatcherowi chwilę na gotowość.
            time.sleep(1.0)
    env = {
        "HOME": info.pw_dir,
        "USER": info.pw_name,
        "LOGNAME": info.pw_name,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "XDG_RUNTIME_DIR": f"/run/user/{info.pw_uid}",
        "DISPLAY": display,
        "XAUTHORITY": _find_xauthority(info, session_env),
        "DBUS_SESSION_BUS_ADDRESS": session_env.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{info.pw_uid}/bus"
        ),
    }
    for key in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
                "XDG_SESSION_DESKTOP"):
        if session_env.get(key):
            env[key] = session_env[key]
    # Czasem odczyt env sesji nie zwraca WAYLAND_DISPLAY (albo zwraca
    # XDG_SESSION_TYPE=unspecified). Wtedy aplikacja dostaje tylko DISPLAY
    # i grim nie może zrobić zrzutu tła blokady/pauzy. Uzupełniamy gniazdo
    # Waylanda z /run/user/<uid>/wayland-*.
    if not env.get("WAYLAND_DISPLAY"):
        try:
            runtime = f"/run/user/{info.pw_uid}"
            for name in sorted(os.listdir(runtime)):
                if name.startswith("wayland-") and not name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = name
                    if session.get("type") == "wayland":
                        env["XDG_SESSION_TYPE"] = "wayland"
                    break
        except Exception:
            pass
    # Na KDE Plasma 6 sesja jest Waylandowa, a aplikacja działa przez
    # XWayland. Backend GTK pystray próbuje utworzyć powiadomienie DBus
    # jeszcze przed startem plasmashell i kończy się timeoutem. Backend
    # AppIndicator/StatusNotifierItem jest natywny dla KDE i nie ma tego
    # problemu; wymaga jednak DISPLAY, który przekazujemy powyżej.
    if session.get("type") == "wayland":
        env["PYSTRAY_BACKEND"] = "appindicator"
    command = [LAUNCHER] if os.path.exists(LAUNCHER) else [sys.executable, APP]
    try:
        groups = os.getgrouplist(info.pw_name, info.pw_gid)
    except Exception:
        groups = [info.pw_gid]
    kwargs = {
        "env": env,
        "cwd": info.pw_dir,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "start_new_session": True,
    }
    try:
        process = subprocess.Popen(
            command,
            user=info.pw_uid,
            group=info.pw_gid,
            extra_groups=groups,
            **kwargs,
        )
        log(f"{info.pw_name}: uruchomiono bezpośrednio PID {process.pid}")
        return True
    except Exception as exc:
        log(f"{info.pw_name}: bezpośredni start nieudany: {exc}")
        return False


def main():
    parser = argparse.ArgumentParser(description="JellyfishPC root watchdog")
    parser.add_argument("--once", action="store_true", help="jeden przebieg")
    parser.add_argument("--dry-run", action="store_true", help="tylko pokaż, co by zrobił")
    args = parser.parse_args()

    if os.geteuid() != 0 and not args.dry_run:
        print("linux_watchdog.py musi działać jako root (albo użyj --dry-run).", file=sys.stderr)
        return 1

    filter_users, retry_seconds, tick_seconds, wayland = load_config()
    log(
        f"start: users={sorted(filter_users) or 'wszyscy human'}, "
        f"retry={retry_seconds}s, tick={tick_seconds}s, wayland={wayland}"
    )

    last_attempt = {}
    service_attempts = {}

    while True:
        try:
            sessions = get_sessions()
        except Exception as exc:
            log(f"błąd listy sesji: {exc}")
            sessions = []

        for session in sessions:
            info = _user_info(session["uid"])
            if not _user_allowed(info, filter_users, wayland, session["type"]):
                continue

            # Usuń drop-iny/maski/autostart, które dziecko mogło utworzyć,
            # żeby user unit nie startował aplikacji.
            if not args.dry_run and _cleanup_user_persistence(info):
                machine = f"{info.pw_name}@.host"
                _run(["systemctl", "--user", f"--machine={machine}",
                      "daemon-reload"], timeout=8)
                _run(["systemctl", "--user", f"--machine={machine}",
                      "reset-failed", SERVICE], timeout=8)

            expected_display = _session_display(session)
            if _app_running(info.pw_uid, expected_display):
                last_attempt.pop(info.pw_uid, None)
                service_attempts.pop(info.pw_uid, None)
                continue

            now = time.monotonic()
            previous = last_attempt.get(info.pw_uid, 0.0)
            if now - previous < retry_seconds:
                continue
            last_attempt[info.pw_uid] = now

            if args.dry_run:
                log(f"{info.pw_name}: BRAK aplikacji - uruchomiłbym ją")
                continue

            # W sesji Wayland user service nie dostaje DISPLAY/XWaylandu
            # (systemd user manager nie zna środowiska kompozytora). Dlatego
            # uruchamiamy bezpośrednio z env sesji, gdzie DISPLAY=:N jest
            # znany, i wymuszamy backend AppIndicator.
            if session.get("type") == "wayland":
                if not _start_direct(info, session):
                    log(f"{info.pw_name}: nie udało się uruchomić aplikacji (Wayland)")
                continue

            started = _start_user_service(info)
            if started:
                service_attempts[info.pw_uid] = service_attempts.get(info.pw_uid, 0) + 1
                log(f"{info.pw_name}: user service start (próba {service_attempts[info.pw_uid]})")
                # Daj user service'owi czas na podniesienie procesu. Dopiero
                # po kilku nieudanych próbach używamy startu bezpośredniego -
                # inaczej dwa procesy startowały równolegle.
                if _wait_for_app(info.pw_uid, timeout=5.0, expected_display=expected_display):
                    service_attempts.pop(info.pw_uid, None)
                    last_attempt.pop(info.pw_uid, None)
                    continue
                if service_attempts[info.pw_uid] < 4:
                    continue
            if _app_running(info.pw_uid, expected_display):
                continue
            if not _start_direct(info, session):
                log(f"{info.pw_name}: nie udało się uruchomić aplikacji")

        if args.once:
            return 0
        time.sleep(tick_seconds)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
