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
import socket
import sys
import time

import paths

PIPE_NAME = r"\\.\pipe\JellyfishPCBroker"

# Linux: broker działa jako root i nasłuchuje na gnieździe Unix. Ścieżka
# musi być krótka (limit sun_path), dlatego /run, a nie katalog danych.
# Ścieżka jest STAŁA (nie z env) - dziecko nie może podstawić własnego
# „brokera”, który akceptowałby dowolny PIN.
UNIX_SOCKET = "/run/jellyfishpc/broker.sock"
_IS_LINUX = sys.platform.startswith("linux")
_IS_WINDOWS = sys.platform.startswith("win")
# Flaga „jestem procesem brokera” jest ustawiana JAWNIE przez linux_broker.py
# (broker_client._IN_BROKER_PROCESS = True), NIE z env - dziecko mogłoby
# ustawić JELLYFISHPC_LINUX_BROKER=1 i ominąć kierowanie odczytów przez
# brokera. Domyślnie False (proces użytkownika).
_IN_BROKER_PROCESS = False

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

# Pliki wrażliwe (role kont, PIN, dane bazy) - nigdy nie używamy dla nich
# zapasowej kopii w katalogu użytkownika (zapisywalnym przez dziecko).
_NO_FALLBACK = frozenset({"accounts", "global_settings", "firebase"})


class BrokerUnavailable(Exception):
    """broker_server.py nie odpowiada (nie wystartował jeszcze po starcie
    komputera, został ręcznie zatrzymany, albo zadanie w Harmonogramie
    Zadań zniknęło). Wołający sam decyduje, co zrobić dalej (najczęściej:
    zwrócić wartości domyślne dla odczytu, albo pokazać błąd dla zapisu)."""


def _unix_connect(timeout_s: float = 5.0):
    """Połączenie z brokerem na Linuksie (jedno żądanie = jedno połączenie)."""
    deadline = time.time() + timeout_s
    while True:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(15.0)
            s.connect(UNIX_SOCKET)
            return s
        except OSError as e:
            if time.time() >= deadline:
                raise BrokerUnavailable(
                    f"Nie mozna polaczyc sie z brokerem ({UNIX_SOCKET}): {e}") from e
            time.sleep(0.2)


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
        # Nie podmieniaj PIN-u, który użytkownik właśnie wpisał, na PIN
        # zapamiętany po wcześniejszym poprawnym logowaniu - inaczej każdy
        # kolejny (błędny) PIN byłby sprawdzany jako ten zapamiętany i ZAWSZE
        # przechodził.
        return req
    req["pin"] = _pin_proof["pin"]
    _pin_proof["until"] = min(now + PIN_PROOF_TTL_S, _pin_proof["hard_until"])     # przesuwane okno
    return req


def _roundtrip(request: dict) -> dict:
    """Jedno żądanie do brokera (jedno żądanie = jedno połączenie)."""
    payload = json.dumps(_attach_pin(request), ensure_ascii=False).encode("utf-8") + b"\n"
    if _IS_LINUX:
        s = _unix_connect()
        try:
            s.sendall(payload)
            chunks = []
            total = 0
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > (1 << 20):
                    raise BrokerUnavailable("odpowiedz brokera jest za duza")
                if chunk.endswith(b"\n"):
                    break
            raw = b"".join(chunks)
        finally:
            try:
                s.close()
            except Exception:
                pass
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise BrokerUnavailable(f"nieprawidlowa odpowiedz brokera: {e}") from e

    _, win32file, _, _ = _ensure_pywin32()
    handle = _connect()
    try:
        win32file.WriteFile(handle, payload[:-1])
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


# ---- profil czasu / kiosk (Linux, katalog roota) ----------------------

_heartbeat_lock = threading.Lock()
_heartbeat_started = False


def start_heartbeat(interval: float = 15.0) -> None:
    """Uruchamia wątek piszący przez brokera znacznik życia procesu.

    Beat trafia do rootowego RUNTIME_DIR (heartbeat-linux-<uid>) i pozwala
    rootowemu watchdogowi odróżnić działającą aplikację od zawieszonej.
    Działa także przy pauzie (gdy timer nie woła brokera).
    """
    global _heartbeat_started
    if not _IS_LINUX or _IN_BROKER_PROCESS:
        return
    with _heartbeat_lock:
        if _heartbeat_started:
            return
        _heartbeat_started = True
    pid = os.getpid()

    def _run():
        wait = max(5.0, float(interval))
        while True:
            try:
                profile_read(pid=pid)
            except Exception:
                pass
            time.sleep(wait)

    threading.Thread(target=_run, daemon=True, name="BrokerHeartbeat").start()


def profile_read(pid=None) -> dict:
    r = _roundtrip({"op": "profile_read", "pid": pid})
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def profile_tick(seconds: float, pid=None) -> dict:
    r = _roundtrip({"op": "profile_tick", "seconds": seconds, "pid": pid})
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def profile_mutate(action: str, data: dict = None, sid: str = None, pid=None) -> dict:
    req = {"op": "profile_mutate", "action": action, "pid": pid}
    if data:
        req.update(data)
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def profile_apply_cloud(device_id: str = None) -> dict:
    req = {"op": "profile_apply_cloud"}
    if device_id:
        req["device_id"] = device_id
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def kiosk_lock(sid: str = None) -> dict:
    req = {"op": "kiosk_lock"}
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def kiosk_restore(sid: str = None) -> dict:
    req = {"op": "kiosk_restore"}
    if sid:
        req["sid"] = sid
    r = _roundtrip(req)
    if not r.get("ok"):
        raise BrokerUnavailable(r.get("error", "broker error"))
    return r.get("content") or {}


def broker_read(name: str) -> dict:
    return _call("read", name)


def broker_write(name: str, content: dict) -> None:
    _call("write", name, content)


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


def _appwrite_direct_mode() -> bool:
    """Testy/deweloper jawnie przełączają appwrite_direct w tryb „direct”
    (własne pliki w katalogu tymczasowym) - wtedy nie kierujemy odczytu
    do brokera. W zainstalowanej aplikacji tryb jest „broker”. """
    m = sys.modules.get("appwrite_direct")
    return bool(m is not None and getattr(m, "_MODE", "") == "direct")


def safe_read_json(path: str, config_name: str, default: dict) -> dict:
    # Linux z zainstalowanym chronionym katalogiem: wspólne pliki czytamy
    # WYŁĄCZNIE przez brokera (poza samym procesem brokera, który ma
    # bezpośredni dostęp jako root). Plik w HOME dziecka nie istnieje
    # w tym modelu i nie może być podstawiony.
    if (_IS_LINUX and not _IN_BROKER_PROCESS
            and config_name in CONFIG_FILE_MAP
            and getattr(paths, "USES_SHARED_CONFIG", False)
            and not _appwrite_direct_mode()):
        try:
            return {**default, **broker_read(config_name)}
        except Exception as e:
            try:
                import debug_log
                debug_log.log("broker_client:linux_broker_read_failed",
                              detail=f"config={config_name!r} err={e}")
            except Exception:
                pass
            return dict(default)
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
        # nie "zgubić" ustawień zapisanych tam wcześniej - ale NIGDY dla
        # plików wrażliwych (patrz _NO_FALLBACK).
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
                    detail=f"config={config_name!r} path={path!r} err={e}",
                )
            except Exception:
                pass
            # Na Linuksie NIE czytamy lokalnego fallbacku dla chronionych
            # plików: leży on w HOME dziecka i mógłby zostać podrobiony.
            # Brak brokera = bezpieczne wartości domyślne (fail-closed).
            if config_name in _NO_FALLBACK:
                return dict(default)
            if _IS_LINUX and getattr(paths, "USES_SHARED_CONFIG", False):
                return dict(default)
            try:
                with open(_fallback_path(config_name), "r", encoding="utf-8") as f:
                    return {**default, **json.load(f)}
            except Exception:
                return dict(default)
    except Exception:
        return dict(default)


def safe_write_json(path: str, config_name: str, data: dict) -> None:
    if (_IS_LINUX and not _IN_BROKER_PROCESS
            and config_name in CONFIG_FILE_MAP
            and getattr(paths, "USES_SHARED_CONFIG", False)
            and not _appwrite_direct_mode()):
        broker_write(config_name, data)
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        if not _IS_WINDOWS:
            try:
                os.chmod(path, 0o600)   # sekrety Appwrite nie mogą być 0644
            except OSError:
                pass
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
                    f"config={config_name!r} path={path!r} err={e}"
                ),
            )
        except Exception:
            pass

    # Na Linuksie wspólne pliki są chronione przed dzieckiem i NIE wolno
    # zapisywać ich do HOME - to byłaby cicha dziura pozwalająca ominąć PIN
    # i role. Brak brokera oznacza brak zapisu (bezpiecznie), nie fallback.
    if _IS_LINUX and (getattr(paths, "USES_SHARED_CONFIG", False)
                      or os.path.abspath(path).startswith(os.path.abspath(getattr(paths, "SHARED_ROOT", "")) + os.sep)):
        # Wspólny plik jest chroniony. Cichy powrót udawałby, że zapis się
        # udał (np. role konta) - lepiej zgłosić błąd do UI.
        raise BrokerUnavailable(
            f"nie można zapisać chronionego pliku {config_name!r}: broker niedostępny")

    if config_name in _NO_FALLBACK:
        try:
            import debug_log
            debug_log.log(
                "broker_client:safe_write_json_refused_fallback",
                detail=f"config={config_name!r} - plik wrażliwy; NIE zapisuje fallbacku",
            )
        except Exception:
            pass
        return

    fb = _fallback_path(config_name)
    try:
        os.makedirs(os.path.dirname(fb), exist_ok=True)
        with open(fb, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        if not _IS_WINDOWS:
            try:
                os.chmod(fb, 0o600)
            except OSError:
                pass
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
