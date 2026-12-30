"""
broker_server.py - jedyny proces, który ma prawo bezpośrednio czytać i
zapisywać folder config\\ (PIN, role rodzic/dziecko, dane Appwrite).

Musi działać jako konto SYSTEM (dlatego rejestrowany jest jako zadanie w
Harmonogramie Zadań uruchamiane "przy starcie komputera", NIE "przy
logowaniu" - patrz 2_protect_and_schedule.ps1, sekcja
"BROKER TASK"). Nie pokazuje żadnego okna i nie musi - SYSTEM działa w
sesji 0, całkowicie odizolowanej od pulpitu, więc i tak nic by nie było
widać (to jest dokładnie ten sam powód, przez który main.py NIE MOŻE
działać jako SYSTEM - ale broker_server.py nie potrzebuje pokazywać
żadnego okna, więc tu to ograniczenie nam nie przeszkadza, wręcz jest
pożądane: nic nie miga, nic nie widać dziecku).

Nasłuchuje na nazwanym potoku i dla każdego połączenia obsługuje DOKŁADNIE
jedno żądanie w formacie:
    {"op": "read"|"write", "name": "<jedna z CONFIG_FILE_MAP>", "content": {...}|null}
i odpowiada:
    {"ok": true, "content": {...}}
    {"ok": false, "error": "..."}

BEZPIECZEŃSTWO - PRZECZYTAJ PRZED ZMIANĄ TEGO PLIKU
----------------------------------------------------
Ten proces działa z pełnymi uprawnieniami SYSTEM, a nazwany potok jest
otwarty dla WSZYSTKICH zalogowanych kont (musi być - to dla kont dzieci
jest cały ten mechanizm). Dlatego:
  * NIGDY nie buduj ścieżki z danych przysłanych przez klienta - zawsze
    mapuj przez CONFIG_FILE_MAP i tylko w jedną stronę (klucz -> ścieżka).
  * KTO się połączył, ustalamy z tokenu połączonego klienta (SID konta i
    członkostwo w Administratorach) - nie z tego, co klient o sobie pisze.
  * Co wolno, rozstrzyga broker_core.py (okrojony odczyt, zapis tylko dla
    administratora albo z PIN-em, zapytania do Appwrite z polityką).
  * Sekrety Appwrite są zaszyfrowane DPAPI (secret_store.py) i nigdy nie
    opuszczają tego procesu.
"""

import json
import os
import sys
import threading
import time

import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security
import win32ts

from broker_client import PIPE_NAME, CONFIG_FILE_MAP
import broker_core

try:
    import debug_log
except Exception:
    debug_log = None


def _log(msg: str, error: bool = True):
    if not error:
        try:
            print(f"[broker] {msg}", file=sys.stderr)
        except Exception:
            pass
        return
    if debug_log:
        try:
            debug_log.log(f"[broker] {msg}")
            return
        except Exception:
            pass
    # Fallback, gdyby debug_log też nie mógł nic zapisać - broker działa
    # jako SYSTEM, więc to nie powinno się zdarzyć, ale nie chcemy, żeby
    # brak logu ubił cały proces.
    try:
        print(f"[broker] {msg}", file=sys.stderr)
    except Exception:
        pass


def _security_attributes():
    """SDDL: SYSTEM i Administratorzy - pełna kontrola nad SAMYM POTOKIEM
    (nie plikami - to osobna sprawa, patrz icacls w 2_protect_and_schedule.ps1).
    Uwierzytelnieni użytkownicy (AU, czyli każde zalogowane konto, w tym
    dziecko) - tylko prawo połączenia się i odczytu/zapisu na potoku
    (GR/GW), bez prawa np. zmiany uprawnień samego potoku."""
    sddl = "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)"
    sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        sddl, win32security.SDDL_REVISION_1)
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = sd
    return sa


_ADMIN_SID = win32security.CreateWellKnownSid(
    win32security.WinBuiltinAdministratorsSid, None)
_priv_enabled = False


def _enable_privileges():
    """WTSQueryUserToken wymaga WŁĄCZONEGO SeTcbPrivilege (samo posiadanie
    przez SYSTEM to za mało)."""
    global _priv_enabled
    if _priv_enabled:
        return
    tok = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
    try:
        luid = win32security.LookupPrivilegeValue(None, "SeTcbPrivilege")
        win32security.AdjustTokenPrivileges(
            tok, False, [(luid, win32con.SE_PRIVILEGE_ENABLED)])
        _priv_enabled = True
    finally:
        win32api.CloseHandle(tok)


def _session_user_is_admin(session_id) -> bool:
    """Czy CZŁOWIEK zalogowany w danej sesji jest administratorem?

    Proces aplikacji działa tokenem SYSTEM przesuniętym do sesji
    użytkownika, więc na pulpicie dziecka też wygląda jak administrator.
    Prawdziwą odpowiedź daje token zalogowanego użytkownika tej sesji.

    Gdy nie da się jej ustalić (starszy Windows, brak uprawnienia), wracamy
    do dotychczasowego zachowania (True), żeby nie zablokować panelu
    rodzicowi - ale wtedy zostaje wpis w logu.
    """
    if session_id in (None, 0):
        return True                       # prawdziwy SYSTEM (sesja 0)
    try:
        _enable_privileges()
        token = win32ts.WTSQueryUserToken(int(session_id))
        try:
            impersonation = win32security.DuplicateToken(token, win32security.SecurityImpersonation)
            try:
                return bool(win32security.CheckTokenMembership(impersonation, _ADMIN_SID))
            finally:
                win32api.CloseHandle(impersonation)
        finally:
            win32api.CloseHandle(token)
    except Exception as e:
        _log(f"nie udalo sie ustalic konta sesji {session_id}: {e} "
             f"- wymaga PIN-u rodzica")
        return False


def _caller_from_pipe(pipe_handle) -> broker_core.Caller:
    """Kto się połączył: SID konta i czy token ma włączone członkostwo w
    Administratorach (ImpersonateNamedPipeClient -> token wątku). Przy
    jakimkolwiek błędzie -> konto bez uprawnień (zamknięte domyślnie)."""
    try:
        win32security.ImpersonateNamedPipeClient(pipe_handle)
        try:
            token = win32security.OpenThreadToken(win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)
            sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            sid_str = win32security.ConvertSidToStringSid(sid)
            is_admin = bool(win32security.CheckTokenMembership(token, _ADMIN_SID))
            # Sesja, w której działa proces wołającego - potrzebna, żeby
            # odróżnić prawdziwy SYSTEM od aplikacji uruchomionej tokenem
            # SYSTEM na pulpicie zwykłego użytkownika (dziecka).
            try:
                session_id = win32security.GetTokenInformation(
                    token, win32security.TokenSessionId)
            except Exception:
                session_id = 0
        finally:
            win32security.RevertToSelf()
        # LocalSystem (np. aplikacja uruchomiona przez Watchdoga) jest z definicji
        # rownowazna administratorowi - nie polegamy tylko na CheckTokenMembership.
        session_admin = True
        if sid_str == "S-1-5-18":
            is_admin = True
            session_admin = _session_user_is_admin(session_id)
        return broker_core.Caller(sid_str, is_admin, session_admin)
    except Exception as e:
        _log(f"nie udalo sie ustalic wolajacego: {e}")
        try:
            win32security.RevertToSelf()
        except Exception:
            pass
        return broker_core.Caller(None, False)


_broker = broker_core.Broker()


# Gorny limit rownoczesnych polaczen (watek + bufory na kazde). Chroni przed
# niekontrolowanym wzrostem pamieci, gdyby klienci wisieli (np. dlugie odpytywanie).
_MAX_CLIENTS = 64
_slots = threading.BoundedSemaphore(_MAX_CLIENTS)
ERROR_PIPE_CONNECTED = 535


def _serve_one_client(pipe_handle):
    """Obsluguje juz POLACZONEGO klienta (ConnectNamedPipe robi petla glowna)."""
    try:
        try:
            _, raw = win32file.ReadFile(pipe_handle, 1 << 20)
            caller = _caller_from_pipe(pipe_handle)
            response = _broker.handle(raw, caller)
            win32file.WriteFile(pipe_handle, response)
        finally:
            try:
                win32pipe.DisconnectNamedPipe(pipe_handle)
            except Exception:
                pass
    except Exception as e:
        _log(f"blad obslugi klienta: {e}")
    finally:
        try:
            win32file.CloseHandle(pipe_handle)
        except Exception:
            pass
        _slots.release()


def main():
    _log("startuje (SYSTEM) - chroni config\\ dla kont bez pelnych uprawnien.", error=False)
    broker_core.FILE_MAP.update(CONFIG_FILE_MAP)
    # Profile czasu (data\profiles\<SID>.json) - broker czyta/zmienia je dla
    # procesów bez bezpośredniego dostępu do chronionego folderu danych.
    try:
        import paths
        broker_core.PROFILE_DIR = paths.PROFILES_DIR
    except Exception as e:
        _log(f"nie udalo sie ustawic katalogu profili brokera: {e}")
    # Broker trzyma sesję Appwrite (zaszyfrowaną DPAPI) i wykonuje zapytania.
    import appwrite_direct
    appwrite_direct.set_mode("direct")
    appwrite_direct.use_shared_connections()
    broker_core.audit = lambda msg: _log(msg, error=True)      # odmowy dostepu (bez sekretow) -> do pliku logu
    if _broker.startup_migration():
        _log("jawne sekrety z dawnej wersji zostaly zaszyfrowane", error=False)

    def _renew_loop():
        # Automatyczne odnawianie sesji Appwrite zanim wygasnie (hasla nie opuszczaja brokera).
        while True:
            _broker.renew_tick()
            time.sleep(3 * 3600)
    threading.Thread(target=_renew_loop, daemon=True, name="SessionRenew").start()
    sa = _security_attributes()
    while True:
        _slots.acquire()          # nie twórz kolejnej instancji ponad limit
        try:
            pipe_handle = win32pipe.CreateNamedPipe(
                PIPE_NAME,
                win32pipe.PIPE_ACCESS_DUPLEX,
                win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
                win32pipe.PIPE_UNLIMITED_INSTANCES,
                65536, 65536,
                0,
                sa,
            )
        except Exception as e:
            # Nie powinno się zdarzyć, ale gdyby coś poszlo nie tak przy
            # tworzeniu instancji potoku - odczekaj i sprobuj ponownie,
            # zamiast ubijac caly proces.
            _log(f"nie udalo sie utworzyc instancji potoku: {e}")
            _slots.release()
            time.sleep(2)
            continue

        # KLUCZOWE: czekamy na klienta TUTAJ, w petli glownej. Wczesniej
        # ConnectNamedPipe byl dopiero w watku, wiec petla bez przerwy tworzyla
        # nowe instancje potoku i watki -> brokerowi puchla pamiec do GB.
        try:
            win32pipe.ConnectNamedPipe(pipe_handle, None)
        except pywintypes.error as e:
            if e.winerror != ERROR_PIPE_CONNECTED:     # klient zdazyl sie polaczyc przed wywolaniem
                _log(f"ConnectNamedPipe: {e}")
                try:
                    win32file.CloseHandle(pipe_handle)
                except Exception:
                    pass
                _slots.release()
                time.sleep(0.2)
                continue

        # Polaczony klient idzie do osobnego watku, zeby wolne/zawieszone
        # polaczenie (np. dlugie odpytywanie zdarzen) nie blokowalo kolejnych.
        t = threading.Thread(target=_serve_one_client, args=(pipe_handle,), daemon=True)
        t.start()


if __name__ == "__main__":
    main()
