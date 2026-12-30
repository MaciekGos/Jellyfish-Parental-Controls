"""control_ipc.py - lokalny kanał poleceń do GŁÓWNEJ aplikacji (Linux).

Panel Electrona uruchamia własny proces `ipc_backend.py`. Gdy panel
wywoływał w nim `account.lock_now`, ekran blokady powstawał w procesie
dziecka Electrona - po zamknięciu panelu ginął razem z nim, a w międzyczasie
jego globalny grab blokował klikanie w ekran pauzy z głównego procesu.

Rozwiązanie: główna aplikacja (tray/timer) otwiera gniazdo Unix w katalogu
runtime użytkownika, a `ipc_backend` wysyła tam polecenie `lock_now`.
Blokada powstaje więc tam, gdzie mieszka timer i pauza - w jednym procesie.
Na Windowsie kanał nie jest potrzebny (dotychczasowe zachowanie 1:1).
"""

import atexit
import json
import os
import socket
import sys
import tempfile
import threading


def socket_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(runtime, "jellyfishpc-control-%d.sock" % os.getuid())


_server_sock = None
_server_thread = None
_handlers = {}
_stop = threading.Event()


def _handle_client(conn, handlers):
    try:
        conn.settimeout(5.0)
        buf = b""
        while b"\n" not in buf and len(buf) < 65536:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
        if not buf.strip():
            return
        req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))
        cmd = req.get("cmd")
        params = req.get("params") or {}
        handler = handlers.get(cmd)
        if handler is None:
            resp = {"ok": False, "error": "Nieznane polecenie: %s" % cmd}
        else:
            try:
                result = handler(params)
                resp = {"ok": True, "result": result}
            except Exception as exc:  # noqa: BLE001
                resp = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def stop_server():
    global _server_sock, _server_thread
    _stop.set()
    sock = _server_sock
    _server_sock = None
    if sock is not None:
        try:
            sock.close()
        except Exception:
            pass
    path = socket_path()
    try:
        if os.path.exists(path):
            os.unlink(path)
    except Exception:
        pass
    _server_thread = None


def start_server(handlers):
    """Uruchamia serwer poleceń w wątku tła. Zwraca True, gdy nasłuchuje."""
    global _server_sock, _server_thread, _handlers
    if not sys.platform.startswith("linux"):
        return False
    _handlers = dict(handlers or {})
    path = socket_path()
    stop_server()
    _stop.clear()
    try:
        if os.path.exists(path):
            os.unlink(path)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
        sock.listen(8)
        sock.settimeout(0.5)
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        return False
    _server_sock = sock

    def _loop():
        while not _stop.is_set():
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=_handle_client, args=(conn, _handlers),
                daemon=True, name="ControlIPC",
            ).start()

    _server_thread = threading.Thread(target=_loop, daemon=True, name="ControlIPC")
    _server_thread.start()
    return True


def request(cmd, params=None, timeout=3.0):
    """Wysyła polecenie do głównej aplikacji. Rzuca wyjątek, gdy jej nie ma."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path())
        msg = json.dumps({"cmd": cmd, "params": params or {}},
                         ensure_ascii=False).encode("utf-8") + b"\n"
        s.sendall(msg)
        data = b""
        while b"\n" not in data and len(data) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
    finally:
        try:
            s.close()
        except Exception:
            pass
    if not data.strip():
        raise RuntimeError("Główna aplikacja nie odpowiedziała")
    resp = json.loads(data.split(b"\n", 1)[0].decode("utf-8", "replace"))
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error") or "Główna aplikacja odrzuciła polecenie")
    return resp.get("result")


atexit.register(stop_server)
