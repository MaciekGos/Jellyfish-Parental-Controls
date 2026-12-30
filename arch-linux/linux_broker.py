#!/usr/bin/env python3
"""
linux_broker.py - rootowy broker wspólnych ustawień JellyfishPC na Linuksie.

Odpowiednik broker_server.py z Windows, ale bez nazwanych potoków i bez
Appwrite: na Linuksie proces aplikacji ma własną sesję Appwrite w trybie
direct (pliki 0600 w katalogu użytkownika), natomiast PIN i role kont są
wspólne dla komputera i NIE MOGĄ leżeć w HOME dziecka.

Broker:
  * działa jako root (usługa systemd jellyfishpc-broker.service),
  * nasłuchuje na /run/jellyfishpc/broker.sock (0666 - połączyć może się
    każde konto, ale tożsamość ustalamy z SO_PEERCRED, nie z treści żądania),
  * czyta/zapisuje wyłącznie /var/lib/jellyfishpc/config/*.json,
  * korzysta z tej samej polityki co Windows (broker_core.py): hash PIN-u
    nigdy nie opuszcza brokera, zapis ról/PIN-u wymaga administratora albo
    poprawnego PIN-u, dziecko może zmienić tylko język i ciekawostki.

Pierwsze uruchomienie przenosi dotychczasowe pliki tylko z konta zaufanego
(tego, które uruchomiło instalator) albo z /root - nigdy z dowolnego HOME,
bo dziecko mogłoby podstawić tam własny PIN/role przed startem brokera.
"""

import grp
import json
import os
import pwd
import socket
import socketserver
import struct
import sys
import time

SHARED_ROOT = os.environ.get("JELLYFISHPC_SHARED_ROOT") or "/var/lib/jellyfishpc"
CONFIG_DIR = os.path.join(SHARED_ROOT, "config")
PROFILE_DIR = os.path.join(SHARED_ROOT, "profiles")
RUNTIME_DIR = os.path.join(SHARED_ROOT, "runtime")
SOCKET_PATH = os.environ.get("JELLYFISHPC_BROKER_SOCKET") or "/run/jellyfishpc/broker.sock"
MAX_MESSAGE = 1 << 20

FILE_MAP = {
    "global_settings": os.path.join(CONFIG_DIR, "global_settings.json"),
    "accounts": os.path.join(CONFIG_DIR, "accounts.json"),
    "firebase": os.path.join(CONFIG_DIR, "firebase.json"),
}

# Broker_core importujemy dopiero po ustawieniu ścieżek - jego FILE_MAP
# jest ustawiany jawnie poniżej. Broker jest jedynym procesem z dostępem
# do sekretów Appwrite - bez keyringa użytkownika (plik root 0600).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
_APP_DIR = os.environ.get("JELLYFISHPC_APP_DIR") or "/usr/local/share/jellyfishpc"
if os.path.isdir(_APP_DIR) and _APP_DIR not in sys.path:
    sys.path.append(_APP_DIR)
os.environ["JELLYFISHPC_USE_KEYRING"] = "0"
import broker_core  # noqa: E402
import broker_client  # noqa: E402
# Jawnie oznaczamy TEN proces jako brokera (ma bezpośredni dostęp do
# rootowych plików). W żadnym innym procesie flaga nie może być True -
# nie czytamy jej z env (patrz broker_client._IN_BROKER_PROCESS).
broker_client._IN_BROKER_PROCESS = True


def log(msg: str) -> None:
    print(f"[linux_broker] {msg}", file=sys.stderr, flush=True)


def _ensure_config() -> None:
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    os.makedirs(PROFILE_DIR, mode=0o700, exist_ok=True)
    os.makedirs(RUNTIME_DIR, mode=0o700, exist_ok=True)
    try:
        os.chown(SHARED_ROOT, 0, 0)
        os.chown(CONFIG_DIR, 0, 0)
        os.chown(PROFILE_DIR, 0, 0)
        os.chown(RUNTIME_DIR, 0, 0)
        os.chmod(SHARED_ROOT, 0o700)
        os.chmod(CONFIG_DIR, 0o700)
        os.chmod(PROFILE_DIR, 0o700)
        os.chmod(RUNTIME_DIR, 0o700)
    except OSError:
        pass
    for name, path in FILE_MAP.items():
        if not os.path.exists(path):
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({}, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        try:
            os.chown(path, 0, 0)
            os.chmod(path, 0o600)
        except OSError:
            pass


def _trusted_uid() -> int | None:
    """UID konta, które uruchomiło instalator (zapisany przez roota).

    Tylko ten człowiek jest zaufanym rodzicem przy pierwszej konfiguracji;
    bez tego pliku pierwszy PIN i role wymagają konta w wheel/sudo.
    """
    path = os.path.join(SHARED_ROOT, "trusted_uid")
    try:
        with open(path, "r", encoding="utf-8") as f:
            value = int((f.read() or "").strip())
    except (OSError, ValueError):
        return None
    if value < 0 or value > 2**31:
        return None
    return value


_TRUSTED_UID = _trusted_uid()


def _migrate_legacy() -> None:
    """Jednorazowo przenosi PIN/role z zaufanego konta do chronionego miejsca."""
    candidates = []
    if _TRUSTED_UID is not None:
        try:
            home = pwd.getpwuid(_TRUSTED_UID).pw_dir
            candidates.extend(
                os.path.join(home, ".local", "share", "jellyfishpc", "config", name + ".json")
                for name in FILE_MAP
            )
        except KeyError:
            pass
    candidates.extend(
        os.path.join("/root/.local/share/jellyfishpc/config", name + ".json")
        for name in FILE_MAP
    )
    for name, dest in FILE_MAP.items():
        dest_ready = os.path.exists(dest) and os.path.getsize(dest) > 2
        for src in candidates:
            if os.path.basename(src) != f"{name}.json":
                continue
            if not os.path.exists(src):
                continue
            if dest_ready:
                # Docelowy plik już istnieje, ale stara kopia w HOME
                # (z hashem PIN-u / sesją Appwrite) nie może tam zostać.
                try:
                    os.unlink(src)
                    log(f"usunięto starą kopię {src} (dane już w {dest})")
                except OSError as e:
                    log(f"nie udało się usunąć starej kopii {src}: {e}")
                continue
            try:
                with open(src, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                log(f"pomijam nieczytelny {src}: {e}")
                continue
            tmp = dest + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
            dest_ready = True
            log(f"zmigrowano {src} -> {dest}")
            try:
                os.unlink(src)          # stara kopia w HOME nie może zostać czytelna
            except OSError:
                pass


def _migrate_profile() -> None:
    """Przenosi profil czasu zaufanego konta z HOME do rootowego PROFILE_DIR."""
    if _TRUSTED_UID is None:
        return
    try:
        home = pwd.getpwuid(_TRUSTED_UID).pw_dir
    except KeyError:
        return
    name = f"linux-{_TRUSTED_UID}.json"
    src = os.path.join(home, ".local", "share", "jellyfishpc", "data", "profiles", name)
    dest = os.path.join(PROFILE_DIR, name)
    if os.path.exists(dest) and os.path.getsize(dest) > 2:
        # Profil jest już w katalogu roota - stara kopia w HOME (edytowalna
        # przez dziecko) jest zbędna i nie powinna tam zostać.
        try:
            os.unlink(src)
            log(f"usunięto starą kopię profilu {src}")
        except OSError:
            pass
        return
    try:
        with open(src, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
    except Exception:
        return
    tmp = dest + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
        log(f"zmigrowano profil {src} -> {dest}")
        try:
            os.unlink(src)
        except OSError:
            pass
    except OSError as e:
        log(f"nie udało się zmigrować profilu: {e}")


def _admin_group_ids() -> set:
    gids = set()
    for name in ("wheel", "sudo", "admin"):
        try:
            gids.add(grp.getgrnam(name).gr_gid)
        except KeyError:
            pass
    return gids


_ADMIN_GIDS = _admin_group_ids()


def _caller_for_uid(uid: int, pid: int = 0) -> broker_core.Caller:
    """Tożsamość z jądra (SO_PEERCRED), nigdy z JSON-a klienta."""
    try:
        pw = pwd.getpwuid(uid)
        name = pw.pw_name
    except KeyError:
        name = str(uid)
    try:
        gids = set(os.getgrouplist(name, pwd.getpwuid(uid).pw_gid))
    except Exception:
        gids = set()
    is_admin = uid == 0 or uid == _TRUSTED_UID or bool(gids & _ADMIN_GIDS)
    return broker_core.Caller(f"linux-{uid}", is_admin, pid=pid)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock = self.request
        sock.settimeout(15.0)
        try:
            peer = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            pid, uid, _gid = struct.unpack("3i", peer)
        except OSError as e:
            log(f"nie można ustalić klienta: {e}")
            return
        chunks = []
        total = 0
        try:
            while b"\n" not in b"".join(chunks):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_MESSAGE:
                    return
                chunks.append(chunk)
            raw = b"".join(chunks).split(b"\n", 1)[0]
            if not raw:
                return
            response = _broker.handle(raw, _caller_for_uid(uid, pid))
            sock.sendall(response + b"\n")
        except Exception as e:
            log(f"błąd obsługi klienta uid={uid}: {e}")
            try:
                sock.sendall(json.dumps({"ok": False, "error": "broker error"}).encode("utf-8") + b"\n")
            except Exception:
                pass


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, path: str):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        super().__init__(path, _Handler)
        os.chmod(path, 0o666)


_broker = broker_core.Broker()


def main() -> None:
    _ensure_config()
    _migrate_legacy()
    _migrate_profile()
    broker_core.FILE_MAP.update(FILE_MAP)
    broker_core.PROFILE_DIR = PROFILE_DIR
    broker_core.RUNTIME_DIR = RUNTIME_DIR
    # Broker jest jedynym procesem z sekretami Appwrite (konto root, plik 0600).
    import appwrite_direct
    appwrite_direct.CONFIG_PATH = FILE_MAP["firebase"]
    appwrite_direct.set_mode("direct")
    appwrite_direct.use_shared_connections()
    try:
        if _broker.startup_migration():
            log("jawne sekrety Appwrite zostały zaszyfrowane")
    except Exception as e:
        log(f"migracja sekretów: {e}")
    broker_core.audit = lambda msg: log(msg)

    def _renew_loop():
        while True:
            _broker.renew_tick()
            time.sleep(3 * 3600)

    def _wayfire_loop():
        # Wymuszaj zablokowane skróty, nawet jeśli dziecko przywróci je
        # ręcznie przez gniazdo Wayfire (kompozytor działa w jego sesji).
        while True:
            try:
                broker_core.wayfire_enforce_all()
            except Exception:
                pass
            time.sleep(2.0)
    import threading
    threading.Thread(target=_renew_loop, daemon=True, name="SessionRenew").start()
    threading.Thread(target=_wayfire_loop, daemon=True, name="WayfireEnforce").start()

    os.makedirs(os.path.dirname(SOCKET_PATH), mode=0o755, exist_ok=True)
    try:
        os.chown(os.path.dirname(SOCKET_PATH), 0, 0)
        os.chmod(os.path.dirname(SOCKET_PATH), 0o755)
    except OSError:
        pass
    srv = _Server(SOCKET_PATH)
    log(f"startuje uid={os.geteuid()}; dane={SHARED_ROOT}, socket={SOCKET_PATH}")
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
