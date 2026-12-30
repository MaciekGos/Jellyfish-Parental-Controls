"""control_ipc.py - lokalny kanal polecen do GLOWNEJ aplikacji (Windows).

Panel Electrona uruchamia wlasny proces `JellyfishPC.exe --ipc-backend`.
Gdy panel wywolywal w nim `account.lock_now`, ekran blokady powstawal w
procesie panelu, a nie tam, gdzie mieszka timer:

  * timer w glownej aplikacji dalej odliczal czas (nie byl pauzowany),
  * po wyczerpaniu limitu glowny proces nie widzial aktywnego ekranu
    blokady (LockOverlay._active zyje w innym procesie!) i pokazywal
    odliczanie 30->0 NAD zablokowanym komputerem + dzwonek,
  * zamkniecie panelu zabijalo proces razem z ekranem blokady.

Rozwiazanie: glowna aplikacja (tray + timer + nakladki) nasluchuje na
lokalnym nazwanym potoku Windows (domyslnie dostepny tylko dla biezacego
uzytkownika), a `ipc_backend` wysyla tam polecenia `lock_now`,
`add_minutes` i `remove_minutes`. Kazde polecenie wymaga poprawnego PIN-u
rodzica, ktory jest weryfikowany w glownym procesie. Na systemach innych
niz Windows kanal jest niedostepny (arch-linux ma wlasny, unixowy).

Protokol: wiadomosc JSON (UTF-8) z zapytaniem, wiadomosc JSON z odpowiedzia.
"""

import atexit
import ctypes
import json
import os
import sys
import threading
import time

_PIPE_PREFIX = r"\\.\pipe\JellyfishPCControl-"

_server_handle = None
_server_thread = None
_server_stop = None
_handlers = {}
_stop = threading.Event()

_MAX_MESSAGE = 1024 * 1024


class ControlUnavailable(RuntimeError):
    """Glowna aplikacja nie nasluchuje na kanale (albo nie odpowiedziala)."""


class ControlError(RuntimeError):
    """Glowna aplikacja odrzucila polecenie (np. zly PIN)."""


if sys.platform == "win32":
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _PIPE_ACCESS_DUPLEX = 0x00000003
    _PIPE_TYPE_MESSAGE = 0x00000004
    _PIPE_READMODE_MESSAGE = 0x00000002
    _PIPE_WAIT = 0x00000000
    _PIPE_UNLIMITED_INSTANCES = 255
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3
    _FILE_FLAG_OVERLAPPED = 0x40000000
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _ERROR_FILE_NOT_FOUND = 2
    _ERROR_BROKEN_PIPE = 109
    _ERROR_SEM_TIMEOUT = 121
    _ERROR_PIPE_BUSY = 231
    _ERROR_NO_DATA = 232
    _ERROR_PIPE_CONNECTED = 535
    _ERROR_IO_PENDING = 997
    _WAIT_OBJECT_0 = 0

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _k32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    _k32.CreateNamedPipeW.restype = wintypes.HANDLE
    _k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _k32.ConnectNamedPipe.restype = wintypes.BOOL
    _k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    _k32.DisconnectNamedPipe.restype = wintypes.BOOL
    _k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _k32.FlushFileBuffers.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.ReadFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
    _k32.ReadFile.restype = wintypes.BOOL
    _k32.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
    _k32.WriteFile.restype = wintypes.BOOL
    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.SetNamedPipeHandleState.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    _k32.SetNamedPipeHandleState.restype = wintypes.BOOL
    _k32.CreateEventW.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED),
        ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    _k32.GetOverlappedResult.restype = wintypes.BOOL
    _k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
    _k32.CancelIoEx.restype = wintypes.BOOL


def is_supported() -> bool:
    return sys.platform == "win32"


def _current_user_key() -> str:
    try:
        import windows_accounts
        sid = windows_accounts.get_current_sid()
        if sid:
            return "".join(ch if ch.isalnum() else "_" for ch in str(sid))
    except Exception:
        pass
    name = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return "".join(ch if ch.isalnum() else "_" for ch in name)


def endpoint() -> str:
    return _PIPE_PREFIX + _current_user_key()


def _valid(handle) -> bool:
    return handle not in (None, 0, _INVALID_HANDLE_VALUE)


def _serve_client(handle, handlers):
    buf = ctypes.create_string_buffer(_MAX_MESSAGE)
    n = wintypes.DWORD(0)
    if not _k32.ReadFile(handle, buf, _MAX_MESSAGE, ctypes.byref(n), None):
        return
    if not n.value:
        return
    try:
        req = json.loads(buf.raw[:n.value].decode("utf-8"))
    except Exception:
        return
    if not isinstance(req, dict):
        return
    cmd = req.get("cmd")
    params = req.get("params") or {}
    handler = handlers.get(cmd)
    if handler is None:
        resp = {"ok": False, "error": "Nieznane polecenie: %s" % cmd}
    else:
        try:
            result = handler(params)
            resp = {"ok": True, "result": result}
        except PermissionError as exc:
            resp = {"ok": False, "error": str(exc) or "Brak uprawnien"}
        except Exception as exc:
            resp = {"ok": False,
                    "error": "%s: %s" % (type(exc).__name__, exc)}
    try:
        data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
    except Exception:
        data = json.dumps(
            {"ok": False, "error": "Nie da sie zwrocic wyniku"}).encode("utf-8")
    out = ctypes.create_string_buffer(data, len(data))
    written = wintypes.DWORD(0)
    if _k32.WriteFile(handle, out, len(data), ctypes.byref(written), None):
        _k32.FlushFileBuffers(handle)


def _server_loop(handle, handlers, stop_event, name):
    try:
        while not stop_event.is_set():
            ok = _k32.ConnectNamedPipe(handle, None)
            if not ok:
                err = ctypes.get_last_error()
                if err in (_ERROR_PIPE_CONNECTED, _ERROR_NO_DATA):
                    pass
                elif stop_event.is_set() or err == 6:  # ERROR_INVALID_HANDLE
                    break
                else:
                    time.sleep(0.02)
                    continue
            if stop_event.is_set():
                break
            try:
                _serve_client(handle, handlers)
            except Exception:
                pass
            _k32.DisconnectNamedPipe(handle)
    finally:
        try:
            _k32.DisconnectNamedPipe(handle)
        except Exception:
            pass
        try:
            _k32.CloseHandle(handle)
        except Exception:
            pass


def _poke(name):
    h = _k32.CreateFileW(
        name, _GENERIC_READ | _GENERIC_WRITE, 0, None,
        _OPEN_EXISTING, 0, None)
    if _valid(h):
        try:
            _k32.CloseHandle(h)
        except Exception:
            pass


def stop_server():
    global _server_handle, _server_thread, _server_stop
    _stop.set()
    stop_event = _server_stop
    handle = _server_handle
    thread = _server_thread
    _server_stop = None
    _server_handle = None
    _server_thread = None
    if stop_event is not None:
        stop_event.set()
    if handle is not None:
        sleep = 0.0
        while sleep < 1.5 and thread is not None and thread.is_alive():
            # Glowny watek stoi w ConnectNamedPipe - szturchamy pustym
            # polaczeniem (bez protokolu), zeby petla mogla sie zakonczyc.
            _poke(endpoint())
            thread.join(0.05)
            sleep += 0.05
        if thread is not None and thread.is_alive():
            try:
                _k32.CloseHandle(handle)
            except Exception:
                pass


def start_server(handlers) -> bool:
    """Uruchamia serwer polecen w watku tla. Zwraca True, gdy nasluchuje."""
    global _server_handle, _server_thread, _server_stop, _handlers
    if not is_supported():
        return False
    _handlers = dict(handlers or {})
    stop_server()
    _stop.clear()
    name = endpoint()
    handle = _k32.CreateNamedPipeW(
        name,
        _PIPE_ACCESS_DUPLEX,
        _PIPE_TYPE_MESSAGE | _PIPE_READMODE_MESSAGE | _PIPE_WAIT,
        _PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, None)
    if not _valid(handle):
        return False
    stop_event = threading.Event()
    _server_handle = handle
    _server_stop = stop_event
    thread = threading.Thread(
        target=_server_loop, args=(handle, _handlers, stop_event, name),
        daemon=True, name="ControlIPCListen")
    _server_thread = thread
    thread.start()
    return True


def request(cmd, params=None, timeout=3.0):
    """Wysyla polecenie do glownej aplikacji.

    Rzuca ControlUnavailable, gdy glownej aplikacji nie ma (brak potoku),
    albo ControlError, gdy aplikacja odrzucila polecenie (np. zly PIN).
    """
    if not is_supported():
        raise ControlUnavailable(
            "Kanal kontrolny niedostepny na tej platformie")
    timeout = max(0.1, float(timeout or 3.0))
    name = endpoint()
    deadline = time.monotonic() + timeout
    handle = None
    while True:
        handle = _k32.CreateFileW(
            name, _GENERIC_READ | _GENERIC_WRITE, 0, None,
            _OPEN_EXISTING, _FILE_FLAG_OVERLAPPED, None)
        if _valid(handle):
            break
        err = ctypes.get_last_error()
        if err in (_ERROR_PIPE_BUSY, _ERROR_SEM_TIMEOUT) \
                and time.monotonic() < deadline:
            time.sleep(0.03)
            continue
        raise ControlUnavailable(
            "Glowna aplikacja JellyfishPC nie nasluchuje (blad %s)" % err)
    event = None
    try:
        mode = wintypes.DWORD(_PIPE_READMODE_MESSAGE)
        if not _k32.SetNamedPipeHandleState(
                handle, ctypes.byref(mode), None, None):
            raise ControlUnavailable("Nie udalo sie ustawic trybu potoku")
        payload = json.dumps(
            {"cmd": cmd, "params": params or {}},
            ensure_ascii=False).encode("utf-8")
        event = _k32.CreateEventW(None, False, False, None)
        if not _valid(event):
            raise ControlUnavailable("Brak zasobow systemowych")
        ms = max(1, int(timeout * 1000))

        def _io(func, data, size):
            ov = _OVERLAPPED()
            ov.hEvent = event
            done = wintypes.DWORD(0)
            ok = func(handle, data, size, ctypes.byref(done), ctypes.byref(ov))
            if not ok:
                err = ctypes.get_last_error()
                if err != _ERROR_IO_PENDING:
                    raise ControlUnavailable("Blad potoku (%s)" % err)
                waited = _k32.WaitForSingleObject(event, ms)
                if waited != _WAIT_OBJECT_0:
                    try:
                        _k32.CancelIoEx(handle, ctypes.byref(ov))
                    except Exception:
                        pass
                    raise ControlUnavailable(
                        "Glowna aplikacja nie odpowiedziala")
                if not _k32.GetOverlappedResult(
                        handle, ctypes.byref(ov), ctypes.byref(done), False):
                    raise ControlUnavailable("Blad potoku")
            return done.value

        inbuf = ctypes.create_string_buffer(payload, len(payload))
        _io(_k32.WriteFile, inbuf, len(payload))
        buf = ctypes.create_string_buffer(_MAX_MESSAGE)
        got = _io(_k32.ReadFile, buf, _MAX_MESSAGE)
        if not got:
            raise ControlUnavailable("Pusta odpowiedz glownej aplikacji")
        resp = json.loads(buf.raw[:got].decode("utf-8"))
    except ControlUnavailable:
        raise
    except Exception as exc:
        raise ControlUnavailable(str(exc))
    finally:
        if _valid(event):
            try:
                _k32.CloseHandle(event)
            except Exception:
                pass
        if _valid(handle):
            try:
                _k32.CloseHandle(handle)
            except Exception:
                pass
    if not isinstance(resp, dict) or not resp.get("ok"):
        err = resp.get("error") if isinstance(resp, dict) else None
        raise ControlError(err or "Glowna aplikacja odrzucila polecenie")
    return resp.get("result")


atexit.register(stop_server)
