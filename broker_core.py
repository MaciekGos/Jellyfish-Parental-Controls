"""
broker_core.py - logika brokera (proces SYSTEM) bez zależności od Windowsa.

broker_server.py (cienka warstwa na pywin32) ustala, KTO się połączył
(`Caller`: SID konta i czy to administrator), a całą resztę - co wolno, a
czego nie - rozstrzyga ten moduł. Dzięki temu politykę da się testować
automatycznie, bez Windowsa.

CO SIĘ ZMIENIŁO WZGLĘDEM DAWNEGO BROKERA
----------------------------------------
Dawny broker ufał każdemu, kto potrafił się połączyć z potokiem (patrz
broker_client.py, sekcja „WAŻNE OGRANICZENIE”). W praktyce dziecko mogło
krótkim skryptem odczytać hash PIN-u (SHA-256 bez soli - łamie się w
sekundy), zapisać własny PIN i zmienić swoją rolę na rodzica. Teraz:

  * ODCZYT jest okrojony: hash PIN-u i sekrety Appwrite NIGDY nie opuszczają
    brokera (zostaje flaga `pin_set` i `has_credentials`). PIN sprawdza
    broker (`verify_pin`), z blokadą po kolejnych błędach.
  * ZAPIS wymaga UPRAWNIEŃ: administrator Windows albo PIN dołączony do
    żądania. Konto bez nich może zmienić tylko to, co faktycznie musi
    (ciekawostki, język) - nie PIN, nie role, nie połączenie z bazą.
  * Appwrite: broker trzyma sesję (zaszyfrowaną DPAPI) i sam wykonuje
    zapytania. Dziecko może tylko czytać i aktualizować WŁASNY wiersz stanu
    oraz kasować własne, już wykonane komendy - nie wyda komendy, nie
    odblokuje sobie zdalnej blokady, nie przeczyta cudzych danych.

„Uprzywilejowany” = administrator ALBO poprawny PIN w żądaniu.
"""

import contextlib
import copy
import hashlib
import json
import os
import re
import threading
import time
import secrets as _secrets
from collections import deque
from datetime import date

import appwrite_schema as S
import pin_hash

FILE_MAP = {}                 # nazwa -> ścieżka; ustawia broker_server (albo test)
audit = lambda msg: None      # broker_server podpina zapis do logu brokera (bez sekretów)

MAX_FAILS_BEFORE_LOCK = 5
LOCK_BASE_S = 30
LOCK_MAX_S = 300              # krótko: dziecko, spamując złymi PIN-ami, blokuje tylko na chwilę

HUB_IDLE_STOP_S = 600         # bez odpytywania tyle czasu -> broker zamyka WebSocket
EVENTS_MAX_WAIT_S = 30
EVENTS_BUFFER = 500

UNPRIVILEGED_GLOBAL_FIELDS = ("fun_facts_enabled", "fun_facts_default_enabled",
                              "fun_facts_parent", "fun_facts_updated_at", "language")
STATE_FIELDS = {"device_id", "child_id", "devices", "display_name", "role",
                "daily_limit_minutes", "weekly_limits", "today_used_minutes",
                "remaining_minutes", "last_updated"}


class Caller:
    def __init__(self, sid=None, is_admin=False, session_admin=True):
        self.sid = sid
        self.is_admin = bool(is_admin)
        # Czy CZŁOWIEK zalogowany w sesji, z której przyszło żądanie, jest
        # administratorem. Sam token tego nie mówi: zainstalowana aplikacja
        # działa z tokenem SYSTEM „przesuniętym” do sesji użytkownika
        # (watchdog_app.py), więc jako SYSTEM jest administratorem ZAWSZE -
        # także na pulpicie dziecka. broker_server.py ustala tę wartość
        # z tokenu sesji (WTSQueryUserToken), a nie z treści żądania.
        self.session_admin = bool(session_admin)


# ---------------------------------------------------------------- pliki

def _read_file(name: str) -> dict:
    import os
    path = FILE_MAP[name]
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_file(name: str, content: dict) -> None:
    import os
    path = FILE_MAP[name]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(content, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)         # atomowa podmiana


# ---------------------------------------------------------------- profil czasu
# Profil czasu każdego konta (data\profiles\<SID>.json) leży w tym samym
# chronionym katalogu danych co config\*.json - zwykłe konto nie może otworzyć
# go bezpośrednio (dostaje PermissionError). Wtedy aplikacja pyta o niego
# brokera (SYSTEM), zamiast zakładać sobie osobny plik "zapasowy" w
# %LOCALAPPDATA% (panel i timer pracowały wtedy na DWÓCH różnych plikach i
# czas dodany w panelu nie dochodził do licznika). Dzięki temu wszystkie
# procesy czytają i zmieniają JEDEN, ten sam plik.

PROFILE_DIR = None            # ustawia broker_server (paths.PROFILES_DIR); testy mogą nadpisać

WEEKDAY_KEYS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
]

PROFILE_DEFAULTS = {
    "base_daily_limit_minutes": 120,
    "daily_limit_minutes": 120,
    "weekly_limits": {day: 120 for day in WEEKDAY_KEYS},
    "schedule": {
        "monday":    {"start": "08:00", "end": "22:00"},
        "tuesday":   {"start": "08:00", "end": "22:00"},
        "wednesday": {"start": "08:00", "end": "22:00"},
        "thursday":  {"start": "08:00", "end": "22:00"},
        "friday":    {"start": "08:00", "end": "22:00"},
        "saturday":  {"start": "09:00", "end": "23:00"},
        "sunday":    {"start": "09:00", "end": "22:00"},
    },
    "game_processes": [
        "eurotrucks2.exe", "ets2_x64.exe", "americantruck.exe", "ats.exe",
        "cs2.exe", "csgo.exe", "minecraft.exe", "javaw.exe",
        "fortnite.exe", "roblox.exe", "steam.exe",
    ],
    "warning_sounds": True,
    "today_remaining_minutes": 120.0,
    "today_used_minutes": 0.0,
    "today_date": "",
    "today_countdown_available": True,
    "today_one_minute_used": False,
    "active": True,
    "role": "child",
    "display_name": "",
}

_PROFILE_PRIV_FIELDS = {
    "active", "role", "display_name", "game_processes", "warning_sounds",
    "schedule", "base_daily_limit_minutes",
}

_profile_lock = threading.RLock()


def _profile_path(sid: str) -> str:
    safe = "".join(c for c in str(sid or "") if c.isalnum() or c in "-_")
    if not safe:
        raise ValueError("bad sid")
    base = PROFILE_DIR
    if not base:
        import paths
        base = paths.PROFILES_DIR
    return os.path.join(base, safe + ".json")


@contextlib.contextmanager
def _profile_locked(sid: str):
    """Blokada międzyprocesowa na tym samym pliku <profil>.lock, którego
    używa ConfigManager przy bezpośrednim zapisie (SYSTEM/administrator)."""
    path = _profile_path(sid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _profile_lock:
        fh = None
        locked = False
        try:
            try:
                fh = open(path + ".lock", "a+b")
                try:
                    fh.seek(0, os.SEEK_END)
                    if fh.tell() == 0:
                        fh.write(b"0")
                        fh.flush()
                except Exception:
                    pass
                deadline = time.time() + 2.0
                while True:
                    try:
                        fh.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except Exception:
                        if time.time() >= deadline:
                            break
                        time.sleep(0.01)
            except Exception:
                pass
            yield path
        finally:
            if locked and fh is not None:
                try:
                    if os.name == "nt":
                        import msvcrt
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
            try:
                if fh is not None:
                    fh.close()
            except Exception:
                pass


def _profile_reset_day(profile: dict) -> bool:
    today = date.today().isoformat()
    if profile.get("today_date") == today:
        return False
    profile["today_date"] = today
    profile["today_used_minutes"] = 0.0
    profile["today_countdown_available"] = True
    profile["today_one_minute_used"] = False
    weekly = profile.get("weekly_limits") or {}
    fallback = int(profile.get("base_daily_limit_minutes",
                               PROFILE_DEFAULTS["base_daily_limit_minutes"]))
    try:
        limit = int(weekly.get(WEEKDAY_KEYS[date.today().weekday()], fallback))
    except (TypeError, ValueError):
        limit = int(PROFILE_DEFAULTS["base_daily_limit_minutes"])
    profile["daily_limit_minutes"] = limit
    profile["base_daily_limit_minutes"] = limit
    profile["today_remaining_minutes"] = float(limit)
    return True


def _profile_load(path: str) -> tuple:
    """-> (profil, changed). Błąd odczytu (inny niż brak pliku) leci wyżej -
    lepiej odmówić niż nadpisać prawdziwy profil domyślnymi wartościami."""
    raw = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            raw = loaded
    except FileNotFoundError:
        raw = {}
    profile = copy.deepcopy(PROFILE_DEFAULTS)
    profile.update(raw)
    changed = False
    # migracja starego modelu (bonus + used) - jak w config_manager.py
    if "today_remaining_minutes" not in raw and (
            "today_extra_minutes" in raw or "today_used_minutes" in raw):
        try:
            old_base = int(raw.get("daily_limit_minutes", 120))
            old_extra = float(raw.get("today_extra_minutes", 0) or 0)
            old_used = float(raw.get("today_used_minutes", 0) or 0)
            profile["today_remaining_minutes"] = max(0.0, old_base + old_extra - old_used)
        except (TypeError, ValueError):
            profile["today_remaining_minutes"] = 0.0
        changed = True
    if "today_extra_minutes" in profile:
        profile.pop("today_extra_minutes", None)
        changed = True
    if _profile_reset_day(profile):
        changed = True
    return profile, changed


def _profile_save(path: str, profile: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%s.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            raise
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.02)


def _profile_apply_weekly(profile: dict, limits: dict) -> None:
    fallback = int(profile.get("base_daily_limit_minutes",
                               PROFILE_DEFAULTS["base_daily_limit_minutes"]))
    weekly = {}
    src = profile.get("weekly_limits") or {}
    for day in WEEKDAY_KEYS:
        try:
            weekly[day] = max(0, int(src.get(day, fallback)))
        except (TypeError, ValueError):
            weekly[day] = fallback
    for day, minutes in (limits or {}).items():
        if day not in WEEKDAY_KEYS:
            continue
        try:
            weekly[day] = max(0, int(minutes))
        except (TypeError, ValueError):
            continue
    profile["weekly_limits"] = weekly
    old_limit = int(profile.get("daily_limit_minutes", 0) or 0)
    key = WEEKDAY_KEYS[date.today().weekday()]
    new_limit = int(weekly.get(key, fallback))
    profile["daily_limit_minutes"] = new_limit
    profile["base_daily_limit_minutes"] = new_limit
    delta = new_limit - old_limit
    if delta:
        profile["today_remaining_minutes"] = max(
            0.0, float(profile.get("today_remaining_minutes", 0.0) or 0.0) + delta
        )


def _profile_tick(profile: dict, seconds: float) -> bool:
    try:
        sec = max(0.0, min(600.0, float(seconds)))
    except (TypeError, ValueError):
        sec = 0.0
    if not sec:
        return False
    profile["today_remaining_minutes"] = max(
        0.0, float(profile.get("today_remaining_minutes", 0.0) or 0.0) - sec / 60.0
    )
    profile["today_used_minutes"] = float(
        profile.get("today_used_minutes", 0.0) or 0.0) + sec / 60.0
    return True


def _profile_mutate(path: str, action: str, req: dict, caller: Caller) -> dict:
    profile, _ = _profile_load(path)
    priv = privileged(req, caller)
    action = str(action or "")
    changed = False
    if action == "add_minutes":
        if not priv:
            return {"ok": False, "error": "forbidden"}
        try:
            minutes = max(0, int(req.get("minutes") or 0))
        except (TypeError, ValueError):
            minutes = 0
        profile["today_remaining_minutes"] = float(
            profile.get("today_remaining_minutes", 0.0) or 0.0) + minutes
        profile["today_countdown_available"] = True
        # Czas dodany przez rodzica = nowa sesja: +1 min z popupu znowu
        # dostepne raz (samo +1 min z popupu idzie przez use_one_minute).
        profile["today_one_minute_used"] = False
        changed = True
    elif action == "use_one_minute":
        if profile.get("today_one_minute_used"):
            return {"ok": False, "error": "used"}
        profile["today_remaining_minutes"] = float(
            profile.get("today_remaining_minutes", 0.0) or 0.0) + 1.0
        profile["today_one_minute_used"] = True
        profile["today_countdown_available"] = True
        changed = True
    elif action == "remove_minutes":
        try:
            minutes = max(0, int(req.get("minutes") or 0))
        except (TypeError, ValueError):
            minutes = 0
        profile["today_remaining_minutes"] = max(
            0.0, float(profile.get("today_remaining_minutes", 0.0) or 0.0) - minutes
        )
        changed = True
    elif action == "zero_remaining":
        profile["today_remaining_minutes"] = 0.0
        changed = True
    elif action == "add_used_seconds":
        changed = _profile_tick(profile, req.get("seconds") or 0)
    elif action == "set_countdown":
        value = bool(req.get("value"))
        if value and not priv:
            return {"ok": False, "error": "forbidden"}
        profile["today_countdown_available"] = value
        changed = True
    elif action == "set_weekly_limits":
        if not priv:
            return {"ok": False, "error": "forbidden"}
        limits = req.get("limits")
        if not isinstance(limits, dict):
            return {"ok": False, "error": "bad limits"}
        _profile_apply_weekly(profile, limits)
        changed = True
    elif action == "set_daily_limit":
        if not priv:
            return {"ok": False, "error": "forbidden"}
        try:
            minutes = max(0, int(req.get("minutes") or 0))
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad minutes"}
        key = WEEKDAY_KEYS[date.today().weekday()]
        _profile_apply_weekly(profile, {key: minutes})
        changed = True
    elif action == "set_field":
        if not priv:
            return {"ok": False, "error": "forbidden"}
        key = req.get("key")
        if key not in _PROFILE_PRIV_FIELDS:
            return {"ok": False, "error": "field not allowed"}
        value = req.get("value")
        if key == "role":
            if value not in ("child", "parent", "skipped"):
                return {"ok": False, "error": "bad role"}
        elif key == "display_name":
            value = str(value or "")[:200]
        elif key == "active" or key == "warning_sounds":
            value = bool(value)
        elif key == "game_processes":
            if not isinstance(value, list):
                return {"ok": False, "error": "bad game_processes"}
            value = [str(p) for p in value if str(p).strip()]
        elif key == "base_daily_limit_minutes":
            try:
                value = max(0, int(value))
            except (TypeError, ValueError):
                return {"ok": False, "error": "bad value"}
        elif key == "schedule":
            if not isinstance(value, dict):
                return {"ok": False, "error": "bad schedule"}
        profile[key] = value
        changed = True
    else:
        return {"ok": False, "error": "unknown action"}
    if changed:
        _profile_save(path, profile)
    return {"ok": True, "content": profile}


# ---------------------------------------------------------------- PIN

_fail_lock = threading.Lock()
_fails = {}                       # klucz (sid) -> {"n": int, "until": float, "locks": int}
_proof_cache = {}                 # (sid, sha256(pin)) -> do kiedy uznajemy sprawdzony PIN
PROOF_CACHE_S = 300               # scrypt jest wolny celowo - nie liczymy go przy każdym żądaniu


def _lock_remaining(key) -> float:
    with _fail_lock:
        f = _fails.get(key)
        return max(0.0, f["until"] - time.time()) if f else 0.0


def check_pin(pin, caller: Caller) -> tuple:
    """-> (valid: bool, locked_for_s: float). Brak ustawionego PIN-u = nikt nie
    jest uprzywilejowany przez PIN (administrator i tak ma prawa). Po
    poprawnym PIN-ie ze starym hashem (SHA-256) broker zapisuje nowy (scrypt)."""
    stored = _read_file("global_settings").get("pin_hash", "")
    if not stored or not pin:
        return False, 0.0
    key = caller.sid or "?"
    left = _lock_remaining(key)
    if left > 0:
        return False, left
    ck = (key, hashlib.sha256(str(pin).encode()).hexdigest())
    now = time.time()
    with _fail_lock:
        cached = _proof_cache.get(ck, 0) > now
    ok = cached or pin_hash.verify(str(pin), stored)
    with _fail_lock:
        f = _fails.setdefault(key, {"n": 0, "until": 0.0, "locks": 0})
        if ok:
            f.update(n=0, until=0.0, locks=0)
            _proof_cache[ck] = now + PROOF_CACHE_S
        else:
            f["n"] += 1
            if f["n"] >= MAX_FAILS_BEFORE_LOCK:
                f["until"] = now + min(LOCK_MAX_S, LOCK_BASE_S * (2 ** f["locks"]))
                f["locks"] += 1
                f["n"] = 0
    if ok and not cached and pin_hash.needs_upgrade(stored):
        gs = _read_file("global_settings")
        gs["pin_hash"] = pin_hash.make(str(pin))
        _write_file("global_settings", gs)
        audit("PIN: stary hash SHA-256 zamieniony na scrypt z sola")
    return ok, _lock_remaining(key)


def _forget_proofs():
    with _fail_lock:
        _proof_cache.clear()


def privileged(req: dict, caller: Caller) -> bool:
    return caller.is_admin or check_pin(req.get("pin"), caller)[0]


def _bootstrap_no_pin() -> bool:
    """Pierwsza konfiguracja: nie ma jeszcze PIN-u ani zakończonego kreatora.
    Tylko w tym stanie zapisy ról/PIN-u nie mogą wymagać PIN-u (nie istnieje).
    Flagi siedzą w pliku chronionym przez brokera, więc dziecko nie może
    samego siebie wprowadzić w ten stan."""
    gs = _read_file("global_settings")
    return not gs.get("pin_hash") and not gs.get("onboarding_done")


def privileged_secrets(req: dict, caller: Caller) -> bool:
    """Jak privileged(), ale do operacji WRAŻLIWYCH (PIN, role, połączenie
    z bazą): sam token SYSTEM nie wystarcza, jeśli aplikacja działa w sesji
    zwykłego użytkownika. Wtedy potrzebny jest PIN rodzica (panel i tak go
    wymaga) albo trwa pierwsza konfiguracja."""
    if caller.is_admin and caller.session_admin:
        return True
    if check_pin(req.get("pin"), caller)[0]:
        return True
    return _bootstrap_no_pin()


# ---------------------------------------------------------------- odczyt / zapis plików

def _redact(name: str, content: dict) -> dict:
    c = dict(content)
    if name == "global_settings":
        c["pin_set"] = bool(c.pop("pin_hash", ""))
        c["pin_hash"] = ""
    elif name == "firebase":
        has = bool(c.pop("secrets_blob", "")) or bool(c.get("session_secret"))
        for k in ("session_secret", "session_expires_at", "session_issued_at", "account_email",
                  "account_password", "access_token", "refresh_token", "anon_key"):
            c.pop(k, None)
        c["has_credentials"] = has
    return c


def _do_write(name: str, incoming: dict, req: dict, caller: Caller):
    existing = _read_file(name)
    priv = privileged(req, caller)
    # PIN, role i dane połączenia są wrażliwe - patrz privileged_secrets().
    priv_secrets = privileged_secrets(req, caller)
    incoming = dict(incoming or {})

    if name == "global_settings":
        incoming.pop("pin_set", None)
        if priv_secrets:
            if not incoming.get("pin_hash"):
                incoming["pin_hash"] = existing.get("pin_hash", "")   # okrojony odczyt nie niesie hasha
            elif incoming["pin_hash"] != existing.get("pin_hash"):
                _forget_proofs()                                     # PIN zmieniony
            _write_file(name, incoming)
            return None
        merged = dict(existing)
        for k in UNPRIVILEGED_GLOBAL_FIELDS:
            if k in incoming:
                merged[k] = incoming[k]
        _write_file(name, merged)
        return None

    if name == "firebase":
        if not priv_secrets:
            return "forbidden"
        for k in ("secrets_blob", "session_secret", "session_expires_at", "session_issued_at"):
            incoming.pop(k, None)
        incoming.pop("has_credentials", None)
        merged = {**incoming, "secrets_blob": existing.get("secrets_blob", "")}
        _write_file(name, merged)
        return None

    if name in ("accounts",):
        if not priv_secrets:
            return "forbidden"
        _write_file(name, incoming)
        return None

    if not priv:                                 # settings (rzadki fallback) i reszta
        return "forbidden"
    _write_file(name, incoming)
    return None


# ---------------------------------------------------------------- Appwrite: polityka zapytań

_ROWS_RE = re.compile(r"^/tablesdb/([^/]+)/tables/([a-z_]+)/rows(?:/([^/]+))?$")


def _own_device(caller: Caller):
    """device_id dziecka przypisanego do konta wołającego (albo None)."""
    if not caller.sid:
        return None
    acc = (_read_file("accounts") or {}).get(caller.sid) or {}
    if acc.get("role") != "child":
        return None
    return acc.get("device_id") or acc.get("username")


def _neutral_ack(new_commands: dict, current: dict) -> bool:
    """Dziecko może tylko ZEROWAĆ wykonane komendy; stan blokady zostaje taki,
    jaki ustawił rodzic."""
    return (not new_commands.get("add_minutes") and not new_commands.get("remove_minutes")
            and new_commands.get("set_daily_limit", -1) in (-1, None)
            and not new_commands.get("weekly_limits")
            and new_commands.get("device_locked") == (current or {}).get("device_locked"))


def check_aw_policy(req: dict, caller: Caller, cfg: dict, fetch_commands):
    """-> None gdy wolno, inaczej tekst błędu."""
    method = (req.get("method") or "").upper()
    m = _ROWS_RE.match(req.get("path") or "")
    if not m or method not in ("GET", "POST", "PATCH", "DELETE"):
        return "path not allowed"
    db, table, row_id = m.groups()
    if db != (cfg.get("database_id") or S.DATABASE_ID) or table not in S.ALL_TABLES:
        return "path not allowed"
    if privileged(req, caller):
        return None

    own = _own_device(caller)
    if not own:
        return "forbidden"
    own_id = S.row_id_for_device(own)
    body = req.get("data") or {}
    data = body.get("data") if isinstance(body, dict) else None
    data = data if isinstance(data, dict) else {}

    # Tworzenie (POST): $id wiersza jest w treści żądania, ścieżka jest bez niego;
    # GET/PATCH/DELETE: $id jest w ścieżce.
    target = body.get("rowId") if method == "POST" else row_id
    if method == "POST" and row_id is not None:
        return "forbidden"

    if table == S.T_CHILDREN:
        if target != own_id:
            return "forbidden"
        if method == "GET":
            return None
        if method in ("PATCH", "POST"):
            if not set(data) <= STATE_FIELDS | {"commands"}:
                return "forbidden"
            if "device_id" in data and data["device_id"] != own:
                return "forbidden"
            # Rola w wierszu nie może być podniesiona przez konto dziecka
            # (wiersz czyta m.in. apka mobilna).
            if data.get("role") not in (None, "child"):
                return "forbidden"
            if "commands" in data:
                try:
                    newc = json.loads(data["commands"]) if isinstance(data["commands"], str) else data["commands"]
                except ValueError:
                    return "forbidden"
                cur = fetch_commands(own_id) if method == "PATCH" else dict(S.DEFAULT_COMMANDS)
                if not isinstance(newc, dict) or not _neutral_ack(newc, cur):
                    return "forbidden"
            return None
        return "forbidden"

    if table == S.T_FACTS_SYNC and method == "GET" and row_id == S.SINGLETON_ID:
        return None

    if table == S.T_TIME_REQUESTS and method in ("PATCH", "POST") and target == own_id:
        if set(data) <= {"device_id", "status", "timestamp"} and data.get("device_id", own) == own \
                and data.get("status", "pending") == "pending":
            return None
    return "forbidden"


# ---------------------------------------------------------------- Realtime (po stronie brokera)

class Hub:
    """Trzyma JEDNO połączenie Realtime z Appwrite i kolejkę zdarzeń dla
    wszystkich procesów aplikacji (aw_events). Łączy się leniwie - dopiero
    gdy ktoś pyta o zdarzenia - i rozłącza po HUB_IDLE_STOP_S bezczynności."""

    def __init__(self, listener_factory):
        self._factory = listener_factory
        self._cond = threading.Condition()
        self._events = deque(maxlen=EVENTS_BUFFER)
        self._seq = 0
        self.epoch = f"{int(time.time())}"
        self._listener = None
        self._last_poll = 0.0
        self._sig = None
        self._watch = None

    def _push(self, table, typ, record, _old=None):
        with self._cond:
            self._seq += 1
            self._events.append({"seq": self._seq, "table": table, "type": typ, "record": record})
            self._cond.notify_all()

    def _status(self, _connected, _reason):
        with self._cond:
            self._cond.notify_all()

    def ensure(self, sig):
        with self._cond:
            self._last_poll = time.time()
            if self._listener is not None and sig == self._sig:
                return
            old = self._listener
            self._listener = None
        if old is not None:
            old.stop()
        listener = self._factory(self._push, self._status)
        with self._cond:
            self._listener, self._sig = listener, sig
        listener.start()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True, name="HubWatchdog")
            self._watch.start()

    def _watchdog(self):
        while True:
            time.sleep(30)
            with self._cond:
                lst, idle = self._listener, time.time() - self._last_poll
            if lst is not None and idle > HUB_IDLE_STOP_S:
                lst.stop()
                with self._cond:
                    self._listener = None
                    self._sig = None

    def stop(self):
        with self._cond:
            lst, self._listener, self._sig = self._listener, None, None
        if lst is not None:
            lst.stop()

    def poll(self, since: int, timeout: float, visible, known=None):
        deadline = time.time() + max(0.0, min(timeout, EVENTS_MAX_WAIT_S))
        with self._cond:
            while True:
                self._last_poll = time.time()
                fresh = [e for e in self._events if e["seq"] > since]
                out = [e for e in fresh if visible(e)]
                lst = self._listener
                now_connected = bool(lst and lst.connected)
                # Odpowiadamy od razu także przy ZMIANIE stanu połączenia (i przy pierwszym
                # pytaniu), żeby aplikacja nie czekała na „connected” do końca długiego odpytywania.
                if out or time.time() >= deadline or known is None or now_connected != known:
                    return {"events": out, "seq": self._seq, "epoch": self.epoch,
                            "connected": now_connected,
                            "error": (lst.last_error if lst else "")}
                self._cond.wait(min(1.0, max(0.05, deadline - time.time())))


def _event_visible(req: dict, caller: Caller):
    priv = privileged(req, caller)
    own = None if priv else _own_device(caller)

    def visible(e):
        if priv:
            return True
        if e["table"] == S.T_FACTS_SYNC:
            return True
        if e["table"] == S.T_CHILDREN and own:
            return (e["record"] or {}).get("device_id") == own
        return False
    return visible


# ---------------------------------------------------------------- obsługa żądań

class Broker:
    """Jedna instancja na proces brokera. `appwrite` to moduł appwrite_client
    (importowany leniwie - w testach można podstawić własny)."""

    def __init__(self, appwrite_client=None, appwrite_direct=None):
        self._ac = appwrite_client
        self._direct = appwrite_direct
        self._hub = None

    # leniwy import - broker_core nie ciągnie zależności aplikacji, dopóki nie są potrzebne
    def _mods(self):
        if self._ac is None:
            import appwrite_client as ac
            import appwrite_direct as ad
            self._ac, self._direct = ac, ad
        return self._ac, self._direct

    def _get_hub(self):
        if self._hub is None:
            ac, ad = self._mods()
            import appwrite_realtime

            def factory(on_change, on_status):
                return appwrite_realtime.RealtimeListener(
                    get_config=ad.load_config,
                    tables=[S.T_CHILDREN, S.T_NEW_FACTS, S.T_FACTS_SYNC, S.T_FACTS_REQUEST],
                    on_change=on_change, on_status=on_status)
            self._hub = Hub(factory)
        return self._hub

    def handle(self, raw: bytes, caller: Caller) -> bytes:
        try:
            req = json.loads(raw.decode("utf-8"))
            resp = self._dispatch(req, caller)
            if not resp.get("ok") and resp.get("error") in ("forbidden", "path not allowed"):
                audit(f"ODMOWA op={req.get('op')} name={req.get('name') or req.get('path')} "
                      f"konto={caller.sid} admin={caller.is_admin}")
            return json.dumps(resp, ensure_ascii=False).encode("utf-8")
        except Exception as e:
            # Szczegóły (ścieżki, stan wewnętrzny) zostają w logu brokera -
            # klient dostaje tylko ogólny komunikat.
            audit(f"BLAD wewnetrzny {type(e).__name__} op={req.get('op')} "
                  f"name={req.get('name') or req.get('path')}")
            return json.dumps({"ok": False, "error": "internal error"}).encode("utf-8")

    def _dispatch(self, req: dict, caller: Caller) -> dict:
        op = req.get("op")
        name = req.get("name")

        if op in ("read", "write"):
            if name not in FILE_MAP:
                return {"ok": False, "error": "unknown config name"}
            if op == "read":
                return {"ok": True, "content": _redact(name, _read_file(name))}
            err = _do_write(name, req.get("content"), req, caller)
            return {"ok": False, "error": err} if err else {"ok": True, "content": {}}

        if op == "verify_pin":
            # Brak hasła NIE oznacza „każdy PIN poprawny”. check_pin zwraca
            # False dla pustego/nieustawionego PIN-u; wcześniejszy skrót
            # `valid: True` pozwalał odblokować ekran dowolnym tekstem.
            valid, locked = check_pin(req.get("pin"), caller)
            return {"ok": True, "valid": valid, "locked_for": int(locked)}

        if op == "set_pin":
            existing = _read_file("global_settings")
            if existing.get("pin_hash") and not privileged_secrets(req, caller):
                return {"ok": False, "error": "forbidden"}
            if not existing.get("pin_hash") and not caller.is_admin:
                return {"ok": False, "error": "forbidden"}
            new_pin = str(req.get("new_pin") or "")
            if len(new_pin) < 4:
                return {"ok": False, "error": "pin too short"}
            existing["pin_hash"] = pin_hash.make(new_pin)
            _write_file("global_settings", existing)
            _forget_proofs()
            return {"ok": True, "content": {}}

        if op in ("profile_read", "profile_mutate", "profile_tick"):
            return self._profile_op(op, req, caller)

        ac, ad = self._mods()

        if op == "aw_status":
            return {"ok": True, "content": ad.connection_status()}

        if op == "aw_request":
            cfg = ad.load_config()
            err = check_aw_policy(req, caller, cfg, lambda rid: self._current_commands(cfg, rid))
            if err:
                return {"ok": False, "error": err}
            st, body = ad.call(None, req["method"].upper(), req["path"], req.get("data"), req.get("params"))
            return {"ok": True, "status": st, "body": body}

        if op == "aw_events":
            cfg = ad.load_config()
            if not ad.session_valid(cfg):
                return {"ok": True, "events": [], "seq": 0, "epoch": "", "connected": False,
                        "error": "no valid session"}
            hub = self._get_hub()
            hub.ensure((cfg.get("project_url"), cfg.get("project_id"), cfg.get("database_id"),
                        cfg.get("session_secret")))
            res = hub.poll(int(req.get("since") or 0), float(req.get("timeout") or 25),
                           _event_visible(req, caller), req.get("known"))
            if req.get("epoch") and req["epoch"] != res["epoch"]:
                res["events"] = []
            res["ok"] = True
            return res

        if op in ("aw_provision_account", "aw_provision_manual", "aw_commit_pending", "aw_migrate"):
            # Zmiana połączenia z bazą nie wymaga nowego PIN-u (połączenie nie
            # daje uprawnień do ról, a kreator bywa otwierany z panelu).
            if not privileged(req, caller):
                return {"ok": False, "error": "forbidden"}
            return self._connection_op(op, req, ac, ad)

        return {"ok": False, "error": "unknown op"}

    # ---- profil czasu (Windows): data\profiles\<SID>.json
    #
    # Odczyt/własne zmiany profilu może zlecić każde konto (aplikacja na
    # koncie dziecka musi znać swój pozostały czas); zmiana profilu INNEGO
    # konta oraz dodawanie czasu / limitów / pól wymaga uprawnień (SYSTEM,
    # administrator albo PIN rodzica - jak przy config\*.json).

    def _profile_op(self, op: str, req: dict, caller: Caller) -> dict:
        priv = privileged(req, caller)
        sid = caller.sid
        want = req.get("sid")
        if want:
            want = str(want)
            if want != caller.sid and not priv:
                return {"ok": False, "error": "forbidden"}
            sid = want
        if not sid:
            return {"ok": False, "error": "bad sid"}
        try:
            with _profile_locked(sid) as path:
                if op == "profile_read":
                    profile, changed = _profile_load(path)
                    if changed:
                        _profile_save(path, profile)
                    return {"ok": True, "content": profile}
                if op == "profile_tick":
                    return _profile_mutate(path, "add_used_seconds", req, caller)
                action = str(req.get("action") or "")
                return _profile_mutate(path, action, req, caller)
        except Exception as e:
            audit(f"BLAD profilu {sid}: {e}")
            return {"ok": False, "error": "profile error"}

    # ---- zakładanie / zmiana połączenia (tylko uprzywilejowani)

    _PENDING_TTL_S = 900

    def _pending(self):
        if not hasattr(self, "_pend"):
            self._pend = {}
        now = time.time()
        for h in [h for h, v in self._pend.items() if v["until"] < now]:
            self._pend.pop(h, None)
        return self._pend

    def _connection_op(self, op, req, ac, ad):
        pend = self._pending()
        if op in ("aw_provision_account", "aw_provision_manual"):
            p = dict(req.get("payload") or {})
            try:
                if op == "aw_provision_account":
                    got = ad.provision_account(p["project_url"], p["project_id"], p["oauth_token"],
                                               p.get("hint_user_id") or "", bool(p.get("keep_password")))
                else:
                    got = ad.provision_manual(p["project_url"], p["project_id"], p["email"], p["password"],
                                              bool(p.get("keep_password")))
            except Exception as e:
                return {"ok": False, "error": f"provision failed: {e}"}
            cfg = {"project_url": p["project_url"].rstrip("/"), "project_id": p["project_id"],
                   "database_id": p.get("database_id") or S.DATABASE_ID,
                   "connected_via": "oauth" if op == "aw_provision_account" else "manual", **got}
            handle = _secrets.token_urlsafe(16)
            if len(pend) >= 5:
                pend.pop(next(iter(pend)))
            pend[handle] = {"cfg": cfg, "until": time.time() + self._PENDING_TTL_S}
            return {"ok": True, "content": {"handle": handle, "account_user_id": got["account_user_id"],
                                            "session_expires_at": got["session_expires_at"]}}
        if op == "aw_commit_pending":
            item = pend.pop(req.get("handle"), None)
            if not item:
                return {"ok": False, "error": "unknown or expired handle"}
            cfg = dict(item["cfg"])
            cfg["connected_at"] = int(time.time())
            ad.save_config(cfg)
            ad.reset_renewal_state()
            if self._hub is not None:
                self._hub.stop()
            return {"ok": True, "content": {}}
        # aw_migrate: nowa baza = oczekujące (jeszcze niezatwierdzone) połączenie
        item = pend.get(req.get("handle"))
        if not item:
            return {"ok": False, "error": "unknown or expired handle"}
        new_cfg = dict(item["cfg"])
        return {"ok": True, "content": ac.migrate(ad.load_config(), new_cfg)}

    def renew_tick(self):
        """Wołane okresowo przez broker_server (wątek tła): odnawia sesję, jeśli
        czas, i wysyła codzienny sygnał życia, jeśli projekt jest bezczynny."""
        try:
            _ac, ad = self._mods()
            ad.maybe_renew()
            ad.keepalive()
        except Exception:
            pass

    def _current_commands(self, cfg, row_id):
        ac, ad = self._mods()
        st, row = ad.call(None, "GET", f"/tablesdb/{cfg.get('database_id') or S.DATABASE_ID}"
                          f"/tables/{S.T_CHILDREN}/rows/{row_id}")
        if 200 <= st < 300 and isinstance(row, dict):
            return ac._loads(row.get("commands"), {})
        return {}

    def startup_migration(self):
        """Przy starcie brokera: jawne sekrety z dawnych wersji -> zaszyfrowane."""
        ac, ad = self._mods()
        try:
            return ad.migrate_plaintext_secrets()
        except Exception:
            return False
