"""
browser_open.py - otwieranie linków w DOMYŚLNEJ przeglądarce zalogowanego
użytkownika.

PO CO TO JEST
-------------
JellyfishPC jest uruchamiany przez Watchdoga z tokenem SYSTEM
„przesuniętym” do sesji zalogowanego konta (patrz watchdog_app.py).
Zwykłe webbrowser.open()/os.startfile() działa wtedy w kontekście
SYSTEM, a SYSTEM nie ma żadnej domyślnej przeglądarki (wybór domyślnej
aplikacji jest zapisany per użytkownik, w jego gałęzi rejestru HKCU).
Windows nie wie więc, czym otworzyć link, i zamiast otworzyć stronę
pokazuje okno „Wybierz aplikację, aby otworzyć ten link”.

JAK TO NAPRAWIAMY
-----------------
Gdy proces działa jako SYSTEM, link otwieramy przez
rundll32 url.dll,FileProtocolHandler uruchomione TOKENEM ZALOGOWANEGO
UŻYTKOWNIKA tej sesji (WTSQueryUserToken + CreateProcessAsUser). Dzięki
temu Windows używa jego własnej domyślnej przeglądarki, a sama
przeglądarka NIE działa z uprawnieniami SYSTEM (to ważne ze względów
bezpieczeństwa - nie chcemy przeglądarki z pełnymi prawami).

Poza SYSTEM (uruchomienie ręczne / deweloperskie) działa zwykłe
webbrowser.open().

Używaj WYŁĄCZNIE open_url() do otwierania linków w tej aplikacji.
"""

import os
import sys
import webbrowser

try:
    import debug_log
except Exception:  # pragma: no cover - logowanie jest opcjonalne
    debug_log = None

_SYSTEM_SID = "S-1-5-18"


def _log(where: str, err) -> None:
    if debug_log is None:
        return
    try:
        if isinstance(err, BaseException):
            debug_log.log(where, err)
        else:
            debug_log.log(where, detail=str(err))
    except Exception:
        pass


def _is_safe_url(url: str) -> bool:
    """Tylko zwykłe linki http(s) - żadnych lokalnych plików, innych
    protokołów ani znaków, które mogłyby rozbić wiersz poleceń."""
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u.lower().startswith(("http://", "https://")):
        return False
    return not any(ch in u for ch in ('"', "'", " ", "\t", "\r", "\n", "^", "<", ">", "|"))


def _running_as_system() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import win32api
        import win32con
        import win32security
        tok = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            sid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
            return win32security.ConvertSidToStringSid(sid) == _SYSTEM_SID
        finally:
            win32api.CloseHandle(tok)
    except Exception as e:
        _log("browser_open._running_as_system", e)
        return False


def _enable_privileges() -> None:
    """WTSQueryUserToken i CreateProcessAsUser wymagają, żeby te
    przywileje były WŁĄCZONE (a nie tylko posiadane) w tokenie procesu."""
    import win32api
    import win32con
    import win32security
    tok = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
    try:
        privs = []
        for name in ("SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege",
                     "SeIncreaseQuotaPrivilege"):
            try:
                luid = win32security.LookupPrivilegeValue(None, name)
                privs.append((luid, win32con.SE_PRIVILEGE_ENABLED))
            except Exception:
                pass
        if privs:
            win32security.AdjustTokenPrivileges(tok, False, privs)
    finally:
        win32api.CloseHandle(tok)


def _open_as_session_user(url: str) -> bool:
    """Otwiera link w domyślnej przeglądarce użytkownika, który jest
    zalogowany w TEJ SAMEJ sesji co ten proces. True = proces wystartował."""
    import win32api
    import win32con
    import win32process
    import win32profile
    import win32ts

    _enable_privileges()

    session_id = win32ts.ProcessIdToSessionId(os.getpid())
    user_token = win32ts.WTSQueryUserToken(session_id)
    try:
        env_block = win32profile.CreateEnvironmentBlock(user_token, False)
        system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        rundll32 = os.path.join(system32, "rundll32.exe")
        cmdline = f'"{rundll32}" url.dll,FileProtocolHandler {url}'

        startup = win32process.STARTUPINFO()
        startup.lpDesktop = "winsta0\\default"

        h_process, h_thread, _pid, _tid = win32process.CreateProcessAsUser(
            user_token,
            None,
            cmdline,
            None, None, False,
            win32con.CREATE_UNICODE_ENVIRONMENT | win32con.CREATE_NO_WINDOW,
            env_block,
            system32,
            startup,
        )
        win32api.CloseHandle(h_process)
        win32api.CloseHandle(h_thread)
        return True
    finally:
        win32api.CloseHandle(user_token)


def open_url(url: str) -> bool:
    """Otwiera `url` w domyślnej przeglądarce zalogowanego użytkownika.
    Zwraca True, jeśli udało się zlecić otwarcie linku."""
    if not _is_safe_url(url):
        _log("browser_open.open_url", f"odrzucono niebezpieczny/niepoprawny URL: {url!r}")
        return False
    url = url.strip()

    if _running_as_system():
        try:
            if _open_as_session_user(url):
                return True
        except Exception as e:
            _log("browser_open._open_as_session_user", e)
        # Awaryjnie - lepsze okno wyboru przeglądarki niż brak reakcji.

    try:
        return bool(webbrowser.open(url))
    except Exception as e:
        _log("browser_open.webbrowser.open", e)
        return False
