"""
broker_client.py - most z aplikacji (dowolne konto: rodzic ALBO dziecko)
do broker_server.py (osobny proces działający ZAWSZE jako SYSTEM).

PO CO TO ISTNIEJE
-----------------
Od tej zmiany folder "config\\" (PIN, przypisania ról rodzic/dziecko,
dane Appwrite) jest w 100% zablokowany dla zwykłych (nie-administracyjnych)
kont Windows - patrz 2_protect_and_schedule.ps1. To znaczy,
że proces main.py/tray_app.py działający NA KONCIE DZIECKA (a musi tak
działać, żeby dziecko w ogóle zobaczyło jakiekolwiek okno - patrz
wyjaśnienie o izolacji sesji 0) fizycznie nie może już otworzyć tych
plików bezpośrednio (dostanie PermissionError).

Zamiast tego, gdy bezpośredni odczyt/zapis się nie uda, aplikacja pyta o
te dane broker_server.py - osobny, mały proces uruchomiony jako SYSTEM
(z Harmonogramu Zadań, przy starcie komputera, NIEZALEŻNIE od tego, kto
się zaloguje). SYSTEM ma pełny dostęp do plików, więc robi to w imieniu
aplikacji i odsyła wynik przez nazwany potok (named pipe).

BEZPIECZEŃSTWO: BROKER SAM SPRAWDZA UPRAWNIENIA (patrz broker_core.py)
----------------------------------------------------------------------
Wcześniej broker ufał każdemu, kto potrafił się podłączyć do potoku, a
autoryzacją zajmował się tylko ekran Panelu Rodzica. W praktyce dziecko
mogło więc krótkim skryptem odczytać hash PIN-u (SHA-256 bez soli) i
zapisać własny PIN albo rolę. Teraz decyzje podejmuje sam broker:
  - ODCZYT jest okrojony: hash PIN-u i sekrety Appwrite nie opuszczają brokera
    (zostają flagi `pin_set` i `has_credentials`); PIN sprawdza broker
    (verify_pin, z blokadą po kolejnych błędach),
  - ZAPIS wymaga administratora Windows albo PIN-u dołączonego do żądania
    (remember_pin po poprawnym wpisaniu w Panelu Rodzica; PIN żyje tylko w
    pamięci procesu, PIN_PROOF_TTL_S); wyjątek: ciekawostki i język,
  - zapytania do Appwrite wykonuje broker (aw_request) i odrzuca te, które
    konto wołającego nie ma prawa wykonać (dziecko: tylko własny wiersz).
Nadal obowiązuje (to kluczowe): broker mapuje nazwy na ścieżki WYŁĄCZNIE
przez CONFIG_FILE_MAP poniżej - nigdy dowolna ścieżka od wołającego.

Dodatkowo, jak wcześniej:
To oznacza realną, użyteczną poprawę względem stanu sprzed tej zmiany:
  - zwykłe konto nie może już PRZEGLĄDAĆ folderu config\\ w Eksploratorze
    ani otworzyć tych plików w Notatniku / dowolnym innym programie,
  - każda zmiana idzie przez tę samą, zwalidowaną logikę Pythona
    (np. accounts_store.set_account rzuca błąd przy nieznanej roli),
    a nie przez ręczną edycję JSON-a.
Jeśli w przyszłości zechcecie DODATKOWO wymagać ponownego podania PIN-u
na poziomie samego brokera (obrona w głąb, niezależna od UI) - to osobna,
większa zmiana; z chęcią pomogę, ale to nie jest to, o co proszono w tej
rozmowie.
"""

import json
import threading
import os
import time

import paths

PIPE_NAME = r"\\.\pipe\JellyfishPCBroker"

# pywin32 jest importowany DOPIERO w środku _connect(), nie tutaj na
# górze pliku. Powód: ten moduł jest importowany bezwarunkowo przez
# shared_settings.py/accounts_store.py/appwrite_client.py, także na
# koncie RODZICA/administratora, które nigdy nie potrzebuje brokera
# (ma bezpośredni dostęp do plików). Gdyby pywin32 z jakiegoś powodu
# nie był zainstalowany, chcemy, żeby aplikacja działała normalnie dla
# takiego konta - błąd braku pywin32 ma się pojawić dopiero w momencie,
# gdy broker jest FAKTYCZNIE potrzebny (PermissionError na koncie
# dziecka), a nie przy każdym starcie programu.
_pywin32 = None


def _ensure_pywin32():
    global _pywin32
    if _pywin32 is None:
        import pywintypes
        import win32file
        import win32pipe
        import winerror
        _pywin32 = (pywintypes, win32file, win32pipe, winerror)
    return _pywin32

# Jedyne pliki, o które broker_server.py zgadza się zapytać/zapisać.
# CELOWO domknięta lista (nigdy dowolna ścieżka od klienta) - patrz
# wyjaśnienie bezpieczeństwa w docstringu modułu.
CONFIG_FILE_MAP = {
    "global_settings": paths.GLOBAL_SETTINGS_FILE,
    "accounts": paths.ACCOUNTS_FILE,
    "firebase": paths.FIREBASE_FILE,
    "settings": paths.SETTINGS_FILE,  # rzadki fallback, gdy SID się nie ustali
}

# Pliki, dla których NIE WOLNO używać zapasowej kopii w profilu użytkownika
# (%LOCALAPPDATA%): ten katalog jest w pełni zapisywalny przez dziecko, a te
# pliki zawierają role kont (kto jest rodzicem), stan PIN-u i dane
# połączenia z bazą. Odczyt stamtąd pozwalałby podmienić rolę i wyłączyć
# PIN; zapis tam gubiłby prawdziwe ustawienia. Dla nich jedynym źródłem
# prawdy jest plik w chronionym folderze (albo broker).
_NO_FALLBACK = frozenset({"accounts", "global_settings", "firebase"})


class BrokerUnavailable(Exception):
    """broker_server.py nie odpowiada (nie wystartował jeszcze po starcie
    komputera, został ręcznie zatrzymany, albo zadanie w Harmonogramie
    Zadań zniknęło). Wołający sam decyduje, co zrobić dalej (najczęściej:
    zwrócić wartości domyślne dla odczytu, albo pokazać błąd dla zapisu)."""


def _pipe_server_is_system(handle):
    """Czy serwer drugiego końca potoku to naprawdę SYSTEM (a nie proces
    dziecka, który zajął nazwę potoku, gdy broker nie działał)?

    -> True / False, albo None, gdy nie da się tego ustalić (starsze
    Windows, brak dostępu) - wtedy zachowujemy się jak dotychczas, żeby nie
    zablokować aplikacji na nietypowej konfiguracji.
    """
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_pid = k32.GetNamedPipeServerProcessId
        get_pid.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        get_pid.restype = wintypes.BOOL
        pid = wintypes.ULONG(0)
        if not get_pid(wintypes.HANDLE(int(handle)), ctypes.byref(pid)) or not pid.value:
            return None

        import win32api
        import win32con
        import win32security
        access = getattr(win32con, "PROCESS_QUERY_LIMITED_INFORMATION", 0x1000)
        proc = win32api.OpenProcess(access, False, int(pid.value))
        try:
            tok = win32security.OpenProcessToken(proc, win32con.TOKEN_QUERY)
            try:
                sid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
                return win32security.ConvertSidToStringSid(sid) == "S-1-5-18"
            finally:
                win32api.CloseHandle(tok)
        finally:
            win32api.CloseHandle(proc)
    except Exception:
        return None


def _connect(timeout_s: float = 5.0):
    """Łączy się z potokiem brokera, z ponawianiem prób - przy starcie
    komputera main.py może wystartować w wyścigu z broker_server.py
    (oba z tego samego wyzwalacza), więc potok może jeszcze nie istnieć
    przez ułamek sekundy."""
    pywintypes, win32file, win32pipe, winerror = _ensure_pywin32()
    deadline = time.time() + timeout_s
    while True:
        try:
            handle = win32file.CreateFile(
                PIPE_NAME,
                win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                0, None,
                win32file.OPEN_EXISTING,
                0, None,
            )
            win32pipe.SetNamedPipeHandleState(
                handle, win32pipe.PIPE_READMODE_MESSAGE, None, None)
            # Ktoś inny mógł zająć nazwę potoku, gdy broker nie działał
            # (uprawnienia do nazwy ma każde zalogowane konto). Nie wysyłamy
            # sekretów ani poleceń do potoku, którego serwer nie jest SYSTEM.
            if (_pipe_server_is_system(handle) is False
                    and not os.environ.get("JELLYFISHPC_ALLOW_NON_SYSTEM_BROKER")):
                try:
                    win32file.CloseHandle(handle)
                except Exception:
                    pass
                raise BrokerUnavailable(
                    "potok brokera nie nalezy do procesu SYSTEM - odmawiam polaczenia")
            return handle
        except pywintypes.error as e:
            busy = e.winerror in (winerror.ERROR_PIPE_BUSY,)
            missing = e.winerror in (winerror.ERROR_FILE_NOT_FOUND,)
            if not (busy or missing) or time.time() >= deadline:
                raise BrokerUnavailable(
                    f"Nie mozna polaczyc sie z broker_server.py: {e}") from e
            if busy:
                try:
                    win32pipe.WaitNamedPipe(PIPE_NAME, 1000)
                except pywintypes.error:
                    pass
            else:
                time.sleep(0.2)


# Dowód znajomości PIN-u: po poprawnym wpisaniu PIN-u w Panelu Rodzica
# aplikacja zapamiętuje go W PAMIĘCI tego procesu (nigdy na dysku). Dołączamy
# go do żądań do brokera tylko tam, gdzie jest potrzebny:
#   * zapisy/odczyty plików konfiguracyjnych - zawsze,
#   * operacje na bazie (aw_request/aw_events) - wyłącznie wewnątrz
#     `with use_pin():` (funkcje panelu rodzica), NIE w tle synchronizacji,
#     żeby zwykły ruch konta dziecka nigdy nie niósł uprawnień rodzica.
# Okno jest PRZESUWANE: każde użycie przedłuża ważność o PIN_PROOF_TTL_S
# (rodzic pracujący w panelu nie jest co chwilę odrzucany), ale nie dłużej niż
# PIN_PROOF_MAX_S od wpisania PIN-u.
PIN_PROOF_TTL_S = 600
PIN_PROOF_MAX_S = 7200
_pin_proof = {"pin": None, "until": 0.0, "hard_until": 0.0}
_pin_scope = threading.local()


def remember_pin(pin: str) -> None:
    now = time.time()
    _pin_proof.update(pin=pin, until=now + PIN_PROOF_TTL_S, hard_until=now + PIN_PROOF_MAX_S)


def forget_pin() -> None:
    _pin_proof.update(pin=None, until=0.0, hard_until=0.0)


class use_pin:
    """`with broker_client.use_pin():` - operacje na bazie w tym bloku dołączą PIN."""
    def __enter__(self):
        _pin_scope.depth = getattr(_pin_scope, "depth", 0) + 1

    def __exit__(self, *exc):
        _pin_scope.depth -= 1


def _attach_pin(req: dict) -> dict:
    now = time.time()
    if not (_pin_proof["pin"] and now < _pin_proof["until"] and now < _pin_proof["hard_until"]):
        return req
    if req.get("op") in ("aw_request", "aw_events") and getattr(_pin_scope, "depth", 0) <= 0:
        return req
    if req.get("op") == "verify_pin":
        # Nie podmieniaj wpisanego PIN-u na zapamiętany: po pierwszym
        # poprawnym logowaniu każdy kolejny (także błędny) PIN byłby
        # sprawdzany jako ten zapamiętany i zawsze przechodził.
        return req
    req["pin"] = _pin_proof["pin"]
    _pin_proof["until"] = min(now + PIN_PROOF_TTL_S, _pin_proof["hard_until"])     # przesuwane okno
    return req


def _roundtrip(request: dict) -> dict:
    """Jedno żądanie do brokera (jedno żądanie = jedno połączenie z potokiem)."""
    _, win32file, _, _ = _ensure_pywin32()
    handle = _connect()
    try:
        win32file.WriteFile(handle, json.dumps(_attach_pin(request)).encode("utf-8"))
        _, raw = win32file.ReadFile(handle, 1 << 20)
        return json.loads(raw.decode("utf-8"))
    finally:
        try:
            win32file.CloseHandle(handle)
        except Exception:
            pass


def _call(op: str, name: str, content: dict = None) -> dict:
    if name not in CONFIG_FILE_MAP:
        # Nigdy nie powinno się zdarzyć (wołający zawsze przekazuje jedną
        # ze stałych zdefiniowanych w tym pliku) - ale gdyby jednak, NIE
        # wysyłamy tego do brokera. Dodatkowa warstwa bezpieczeństwa,
        # żeby literówka/regresja w kodzie nigdy nie zamieniła się w
        # "poproś SYSTEM o dowolny plik".
        raise ValueError(f"Nieznana nazwa pliku konfiguracyjnego: {name!r}")
    response = _roundtrip({"op": op, "name": name, "content": content})
    if not response.get("ok"):
        raise BrokerUnavailable(response.get("error", "broker error"))
    return response.get("content") or {}


# ---- Operacje wysokiego poziomu na PIN-ie i bazie (patrz broker_core.py) ----

def verify_pin(pin: str) -> tuple:
    """-> (poprawny: bool, zablokowany_na_sekund: int). Sprawdza BROKER
    (hash PIN-u nigdy nie opuszcza jego procesu)."""
    r = _roundtrip({"op": "verify_pin", "pin": pin})
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return bool(r.get("valid")), int(r.get("locked_for") or 0)


def aw_request(method: str, path: str, data=None, params=None) -> tuple:
    """Zapytanie do bazy wykonane przez brokera -> (status, body). Odmowa
    uprawnień to (403, {"message": "forbidden"}); brak brokera (0, {...})."""
    try:
        r = _roundtrip({"op": "aw_request", "method": method, "path": path,
                        "data": data, "params": params})
    except Exception as e:
        return 0, {"error": f"broker: {e}"}
    if not r.get("ok"):
        return 403, {"message": r.get("error", "forbidden")}
    return int(r.get("status", 0)), r.get("body", {})


def aw_events(since: int, epoch, timeout: float = 25, known=None) -> dict:
    """Długie odpytywanie zdarzeń Realtime trzymanych przez brokera. `known` =
    ostatnio znany stan połączenia (broker odpowie od razu, gdy się zmieni)."""
    r = _roundtrip({"op": "aw_events", "since": since, "epoch": epoch, "timeout": timeout, "known": known})
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r


def aw_status() -> dict:
    try:
        r = _roundtrip({"op": "aw_status"})
        return r.get("content") or {"state": "not_configured", "days_left": None}
    except Exception:
        return {"state": "not_configured", "days_left": None}


def _priv_op(request: dict) -> dict:
    r = _roundtrip(request)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def set_pin(new_pin: str) -> None:
    """Ustawienie PIN-u robi broker (scrypt z solą); wymaga administratora albo
    dotychczasowego PIN-u (remember_pin)."""
    _priv_op({"op": "set_pin", "new_pin": new_pin})
    remember_pin(new_pin)


def aw_provision_account(project_url: str, project_id: str, oauth_token: str,
                         database_id: str = "", hint_user_id: str = "",
                         keep_password: bool = False) -> dict:
    """Po kreatorze OAuth: broker zakłada użytkownika projektu, generuje hasło,
    loguje się i trzyma wszystko zaszyfrowane. Zwraca tylko {handle,
    account_user_id, session_expires_at} - ŻADNYCH sekretów."""
    return _priv_op({"op": "aw_provision_account", "payload": {
        "project_url": project_url, "project_id": project_id, "oauth_token": oauth_token,
        "database_id": database_id, "hint_user_id": hint_user_id,
        "keep_password": keep_password}})


def aw_provision_manual(project_url: str, project_id: str, email: str, password: str,
                        database_id: str = "", keep_password: bool = False) -> dict:
    return _priv_op({"op": "aw_provision_manual", "payload": {
        "project_url": project_url, "project_id": project_id, "email": email,
        "password": password, "database_id": database_id,
        "keep_password": keep_password}})


def aw_commit_pending(handle: str) -> None:
    """Zatwierdza połączenie przygotowane przez aw_provision_* (broker zapisuje
    zaszyfrowany config i przełącza się na nową bazę)."""
    _priv_op({"op": "aw_commit_pending", "handle": handle})


def aw_migrate(handle: str) -> dict:
    """Kopiuje dane ze starej bazy do przygotowanej (jeszcze niezatwierdzonej)."""
    r = _roundtrip({"op": "aw_migrate", "handle": handle})
    if not r.get("ok"):
        return {"stage": "write", "ok": False, "wiped": False}
    return r.get("content") or {}


def broker_read(name: str) -> dict:
    return _call("read", name)


def broker_write(name: str, content: dict) -> None:
    _call("write", name, content)


# ---- profil czasu (data\profiles\<SID>.json) -------------------------------
# Gdy proces nie ma bezpośredniego dostępu do chronionego folderu danych
# (PermissionError), ConfigManager czyta i zmienia profil przez brokera -
# dzięki temu timer, panel i ekran blokady pracują na JEDNYM pliku.

def profile_read(sid: str = None) -> dict:
    req = {"op": "profile_read"}
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def profile_tick(seconds: float, sid: str = None) -> dict:
    req = {"op": "profile_tick", "seconds": seconds}
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def profile_mutate(action: str, data: dict = None, sid: str = None) -> dict:
    req = {"op": "profile_mutate", "action": action}
    if data:
        req.update(data)
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


# ---------------------------------------------------------------------
# Funkcje wysokiego poziomu - TYCH używają shared_settings.py /
# accounts_store.py / appwrite_client.py / tray_app.py zamiast robić
# open()/json.load()/json.dump() samodzielnie. Zachowanie dla konta z
# pełnym dostępem (rodzic/administrator) jest DOKŁADNIE takie samo jak
# przed tą zmianą - broker wchodzi do gry wyłącznie jako fallback po
# PermissionError.
# ---------------------------------------------------------------------

def _fallback_path(config_name: str) -> str:
    """Ostatnia deska ratunku dla safe_read_json/safe_write_json: lokalny
    plik w profilu BIEŻĄCEGO użytkownika Windows (LOCALAPPDATA), zawsze
    zapisywalny niezależnie od uprawnień do paths.CONFIG_DIR i niezależnie
    od tego, czy broker_server.py w ogóle działa. Bez tego, gdy program
    jest uruchomiony bezpośrednio (nie przez Watchdoga z tokenem SYSTEM) w
    momencie gdy folder danych jest już chroniony, a broker akurat nie
    odpowiada (nie zainstalowany/nie wystartował) - zapis kończył się
    nieobsłużonym wyjątkiem (BrokerUnavailable) i ustawienia (PIN, język,
    flaga kreatora, role kont) w ogóle nie były zapisywane, przez co
    aplikacja przy każdym starcie wygląda jakby "wracała do czystych
    ustawień"."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JellyfishPC", "_config_fallback", f"{config_name}.json")


def safe_read_json(path: str, config_name: str, default: dict) -> dict:
    # UWAGA (błąd naprawiony): poprzednia wersja najpierw sprawdzała
    # `os.path.exists(path)` i dopiero potem otwierała plik. Problem:
    # `os.path.exists()` połyka WSZYSTKIE wyjątki (w tym PermissionError)
    # i po prostu zwraca False - więc na koncie, które nie ma NAWET prawa
    # sprawdzenia, czy plik istnieje (a dokładnie tak jest skonfigurowany
    # config\ dla zwykłych kont), ta funkcja nigdy nie widziała
    # PermissionError i NIGDY nie pytała brokera - po cichu zwracała same
    # wartości domyślne, tak jakby plik faktycznie nie istniał. Otwierając
    # plik od razu (bez wcześniejszego exists-check) poprawnie odróżniamy
    # "pliku faktycznie nie ma" (FileNotFoundError - pierwsze uruchomienie,
    # kreator jeszcze nie zapisał configu) od "nie mam prawa go nawet
    # zobaczyć" (PermissionError - tu ma zadziałać broker).
    try:
        with open(path, "r", encoding="utf-8") as f:
            return {**default, **json.load(f)}
    except FileNotFoundError:
        # Pliku nie ma w miejscu docelowym - ale mogliśmy wcześniej zapisać
        # do lokalnego fallbacku (patrz safe_write_json), jeśli w tamtym
        # momencie zapis do path/brokera się nie udał. Sprawdzamy go, żeby
        # nie "zgubić" ustawień zapisanych tam wcześniej. WYJĄTEK: pliki
        # wrażliwe (role, PIN, połączenie) - patrz _NO_FALLBACK.
        if config_name in _NO_FALLBACK:
            return dict(default)
        try:
            with open(_fallback_path(config_name), "r", encoding="utf-8") as f:
                return {**default, **json.load(f)}
        except Exception:
            return dict(default)
    except PermissionError:
        try:
            return {**default, **broker_read(config_name)}
        except Exception as e:
            try:
                import debug_log
                debug_log.log(
                    "broker_client:safe_read_json_broker_unavailable",
                    detail=f"config={config_name!r} path={path!r} err={e} - probuje lokalnego fallbacku",
                )
            except Exception:
                pass
            if config_name in _NO_FALLBACK:
                return dict(default)
            try:
                with open(_fallback_path(config_name), "r", encoding="utf-8") as f:
                    return {**default, **json.load(f)}
            except Exception:
                return dict(default)
    except Exception:
        return dict(default)


def safe_write_json(path: str, config_name: str, data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return
    except PermissionError:
        pass
    except Exception as e:
        try:
            import debug_log
            debug_log.log(
                "broker_client:safe_write_json_unexpected_error",
                exc=e,
                detail=f"config={config_name!r} path={path!r} - probuje mimo to zapisac przez broker/fallback",
            )
        except Exception:
            pass

    try:
        broker_write(config_name, data)
        return
    except Exception as e:
        try:
            import debug_log
            debug_log.log(
                "broker_client:safe_write_json_broker_unavailable",
                detail=(
                    f"config={config_name!r} path={path!r} err={e} - zapisuje zamiast tego do "
                    f"lokalnego fallbacku {_fallback_path(config_name)!r}, zeby NIE STRACIC ustawien"
                ),
            )
        except Exception:
            pass

    if config_name in _NO_FALLBACK:
        try:
            import debug_log
            debug_log.log(
                "broker_client:safe_write_json_refused_fallback",
                detail=(f"config={config_name!r} - plik wrażliwy; NIE zapisuje "
                        "do profilu użytkownika (mógłby zostać podmieniony)"),
            )
        except Exception:
            pass
        return

    fb = _fallback_path(config_name)
    try:
        os.makedirs(os.path.dirname(fb), exist_ok=True)
        with open(fb, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        try:
            import debug_log
            debug_log.log(
                "broker_client:safe_write_json_fallback_failed",
                exc=e,
                detail=f"config={config_name!r} - USTAWIENIA NIE ZOSTALY ZAPISANE NIGDZIE W TYM URUCHOMIENIU!",
            )
        except Exception:
            pass
