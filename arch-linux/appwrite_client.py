"""
appwrite_client.py - komunikacja z bazą Appwrite (TablesDB): stan dziecka
(`children`), komendy z Panelu Rodzica/apki mobilnej, ciekawostki
(`fun_facts_sync`/`new_facts`) i nasłuch Realtime.

Zastępuje dawny supabase_client.py. Publiczne funkcje mają te same nazwy
i znaczenie (is_configured, push_state, list_children, send_command_to_child,
start_sync...), więc reszta aplikacji prawie się nie zmieniła.

MODEL ZAUFANIA
--------------
Procesy aplikacji (konto dziecka i rodzica) NIE widzą żadnych sekretów
Appwrite. Sesję przechowuje wyłącznie broker (proces SYSTEM) - zaszyfrowaną
DPAPI, patrz secret_store.py i appwrite_direct.py - i to ON wykonuje
zapytania do bazy, po sprawdzeniu, że konkretny wołający ma do nich prawo
(broker_core.py): dziecko może czytać i aktualizować tylko własny wiersz
stanu, a nie może wydawać komend ani czytać cudzych danych. E-mail i hasło
użytkownika projektu leżą tylko w zaszyfrowanym bloku brokera i służą mu do
AUTOMATYCZNEGO odnawiania sesji (appwrite_direct.maybe_renew); aplikacja
pokazuje komunikat dopiero, gdy się to nie uda (connection_status(),
check_connection_alert()).

FORMAT DANYCH
-------------
Appwrite nie ma kolumn JSON - `weekly_limits`, `commands` i `facts` to tekst
JSON w kolumnach string (kodowanie/dekodowanie robią funkcje poniżej).
Wiersze `children` i `time_requests` mają $id wyliczone z device_id
(appwrite_schema.row_id_for_device), a samo `device_id` jest też zwykłym polem.
"""

import json
import os
import time
import threading
import urllib.request
import urllib.parse
import urllib.error

import windows_accounts
import accounts_store
import broker_client
import debug_log
import paths
import appwrite_http as _http
import appwrite_direct as _direct
import appwrite_realtime
import appwrite_schema as S

# Celowo POD STARYM kluczem "firebase" / starą ścieżką (paths.FIREBASE_FILE)
# - broker_client.py / broker_server.py (proces SYSTEM obsługujący dostęp
# z konta dziecka) mają zamkniętą listę znanych plików (CONFIG_FILE_MAP) i
# nie trzeba jej ruszać, mimo że treść pliku to teraz dane Appwrite.
DEFAULT_CONFIG = _direct.DEFAULT_CONFIG
CONFIG_PATH = _direct.CONFIG_PATH
HTTP_TIMEOUT_S = _http.HTTP_TIMEOUT_S

_config = None  # nieużywane jako cache - konfiguracja jest zawsze czytana na bieżąco z dysku
_sync_thread = None
_running = False


def _load_config() -> dict:
    """Config BEZ sekretów (w trybie „broker”) albo z nimi (tryb „direct”,
    tylko broker/testy) - patrz appwrite_direct.py."""
    return _direct.load_config()


def _save_config(cfg: dict):
    _direct.save_config(cfg)


def _current_identity() -> tuple:
    sid = windows_accounts.get_current_sid()
    acc = accounts_store.get_account(sid) if sid else None
    if acc:
        device_id = acc.get("device_id") or acc.get("username") or "device"
        role = acc.get("role", "child")
        display_name = acc.get("display_name") or acc.get("username") or device_id
        return device_id, role, display_name
    username = windows_accounts.get_current_username() or "device"
    return username, "child", username


def _cfg_ready(cfg: dict) -> bool:
    return (bool(cfg.get("project_url")) and bool(cfg.get("project_id"))
            and bool(cfg.get("database_id"))
            and bool(cfg.get("has_credentials") or cfg.get("session_secret")))


def is_configured() -> bool:
    cfg = _load_config()
    device_id, _, _ = _current_identity()
    return _cfg_ready(cfg) and bool(device_id)


def get_mode(cfg: dict = None) -> str:
    """Zachowane dla zgodności wstecznej (stare wywołania sprawdzające
    tryb basic/advanced) - baza jest zawsze Appwrite."""
    return "appwrite"


# ---------------------------------------------------------------------
# Niskopoziomowe HTTP
# ---------------------------------------------------------------------

origin_header = _http.origin_header
http_json = _http.http_json
extract_session_secret = _http.extract_session_secret
login = _http.login


# ---------------------------------------------------------------------
# Sesja i zapytania
# ---------------------------------------------------------------------
#
# Proces aplikacji (konto dziecka/rodzica) NIE ma sekretów: zapytania do
# bazy wykonuje za niego broker (broker_core.aw_request), który sam
# sprawdza, czy to zapytanie wolno temu wołającemu wykonać. Tryb „direct”
# (broker, testy) rozmawia z Appwrite bezpośrednio.

def _ensure_session() -> dict:
    """Aktualny config. Sesji nie odnawiamy automatycznie (nie mamy hasła):
    gdy wygaśnie, connection_status() pokaże to użytkownikowi."""
    return _load_config()


def connection_status() -> dict:
    """{"state": "not_configured"|"ok"|"expiring"|"expired"|"paused", "days_left"}."""
    if _direct.get_mode() == "broker":
        return broker_client.aw_status()
    return _direct.connection_status()


def _call3(cfg, method: str, path: str, data=None, params=None, timeout: float = HTTP_TIMEOUT_S):
    """-> (status, body). cfg=None: zapytanie sesją skonfigurowanego
    połączenia (przez brokera w aplikacji, bezpośrednio w trybie „direct”);
    cfg=dict: zapytanie PODANĄ sesją (migrate - dwa projekty naraz)."""
    if cfg is None and _direct.get_mode() == "broker":
        return broker_client.aw_request(method, path, data, params)
    return _direct.call(cfg, method, path, data, params, timeout)


def _call(cfg, method: str, path: str, data=None, params=None):
    st, resp = _call3(cfg, method, path, data, params)
    return (200 <= st < 300), resp


# ---------------------------------------------------------------------
# Wiersze TablesDB
# ---------------------------------------------------------------------

def _db(cfg=None) -> str:
    return ((cfg if cfg is not None else _load_config()).get("database_id") or S.DATABASE_ID)


def _rows_path(table: str, cfg=None, row_id: str = None) -> str:
    p = f"/tablesdb/{_db(cfg)}/tables/{table}/rows"
    return p + (f"/{urllib.parse.quote(row_id, safe='')}" if row_id else "")


def _get_row(table: str, row_id: str, cfg=None):
    """-> (ok, wiersz | None). Brak wiersza (404) to (True, None)."""
    st, resp = _call3(cfg, "GET", _rows_path(table, cfg, row_id))
    if st == 404:
        return True, None
    if 200 <= st < 300 and isinstance(resp, dict):
        return True, resp
    return False, resp


def _list_rows(table: str, cfg=None):
    """-> (ok, [wiersze]). Pobiera wszystkie wiersze stronami po 100 sztuk."""
    out, offset = [], 0
    for _ in range(50):
        params = {"queries[]": [json.dumps({"method": "limit", "values": [100]}),
                                json.dumps({"method": "offset", "values": [offset]})]}
        st, resp = _call3(cfg, "GET", _rows_path(table, cfg), params=params)
        if st == 400 and offset == 0:
            # starszy zapis zapytań (tekstowy)
            params = {"queries[]": ["limit(100)", f"offset({offset})"]}
            st, resp = _call3(cfg, "GET", _rows_path(table, cfg), params=params)
        if not (200 <= st < 300) or not isinstance(resp, dict):
            return False, resp
        page = resp.get("rows")
        if page is None:
            page = resp.get("documents") or []
        out.extend(page)
        offset += len(page)
        if len(page) < 100:
            break
    return True, out


def _upsert_row(table: str, row_id: str, data: dict, cfg=None, create_data: dict = None) -> bool:
    """Utworzenie-lub-aktualizacja wiersza o znanym $id. PATCH scala pola
    (jak `merge-duplicates` w PostgREST); gdy wiersza nie ma (404) - tworzy
    go z `create_data` (pełny wiersz) albo, bez niego, z `data`."""
    st, _ = _call3(cfg, "PATCH", _rows_path(table, cfg, row_id), {"data": data})
    if 200 <= st < 300:
        return True
    if st == 404:
        full = create_data if create_data is not None else data
        st, _ = _call3(cfg, "POST", _rows_path(table, cfg), {"rowId": row_id, "data": full})
        if 200 <= st < 300:
            return True
        if st == 409:     # ktoś utworzył go w międzyczasie
            st, _ = _call3(cfg, "PATCH", _rows_path(table, cfg, row_id), {"data": data})
            return 200 <= st < 300
    return False


def _patch_row(table: str, row_id: str, data: dict, cfg=None) -> bool:
    """Aktualizacja istniejącego wiersza; brak wiersza (404) = nic do zrobienia (True)."""
    st, _ = _call3(cfg, "PATCH", _rows_path(table, cfg, row_id), {"data": data})
    return (200 <= st < 300) or st == 404


def _delete_row(table: str, row_id: str, cfg=None) -> bool:
    st, _ = _call3(cfg, "DELETE", _rows_path(table, cfg, row_id))
    return (200 <= st < 300) or st == 404


# ---------------------------------------------------------------------
# Kodowanie / dekodowanie wierszy
# ---------------------------------------------------------------------

def _loads(value, default):
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return default
    try:
        out = json.loads(value)
        return out if isinstance(out, type(default)) else default
    except Exception:
        return default


def _num(value, default=0):
    return default if value is None else value


def _norm_devices(value, device_id: str = "", display_name: str = "") -> list:
    """Pole `devices` (JSON) -> lista [{"device_id", "name"}].

    Stare wiersze nie mają tego pola (albo jest puste) - wtedy jedynym
    urządzeniem dziecka jest to, którego nazwa jest w `device_id`, więc
    zachowanie jest identyczne jak przed wprowadzeniem grup."""
    out = []
    data = _loads(value, [])
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                did = str(item.get("device_id") or "").strip()
                if did:
                    out.append({"device_id": did,
                                "name": str(item.get("name") or did).strip() or did})
            elif isinstance(item, str) and item.strip():
                out.append({"device_id": item.strip(), "name": item.strip()})
    if not out and device_id:
        out.append({"device_id": device_id, "name": display_name or device_id})
    return out


def _group_meta(commands) -> tuple:
    data = commands if isinstance(commands, dict) else _loads(commands, {})
    if not isinstance(data, dict):
        return "", None
    cid = str(data.get("child_id") or "").strip()
    devs = data.get("devices")
    if isinstance(devs, str):
        devs = _loads(devs, [])
    return cid, (devs if isinstance(devs, list) else None)


def _norm_child(row: dict) -> dict:
    """Wiersz `children` z Appwrite (albo ładunek zdarzenia Realtime) ->
    ten sam kształt, jaki dawniej dawał PostgREST: `weekly_limits` i
    `commands` jako słowniki, liczby zawsze liczbami."""
    row = row or {}
    return {
        "device_id": row.get("device_id") or "",
        "child_id": (row.get("child_id")
                     or _group_meta(row.get("commands"))[0]
                     or row.get("device_id") or ""),
        "devices": _norm_devices(
            row.get("devices") or _group_meta(row.get("commands"))[1],
            row.get("device_id") or "", row.get("display_name") or ""),
        "display_name": row.get("display_name") or row.get("device_id") or "",
        "role": row.get("role") or "child",
        "daily_limit_minutes": _num(row.get("daily_limit_minutes")),
        "weekly_limits": _loads(row.get("weekly_limits"), {}),
        "today_used_minutes": _num(row.get("today_used_minutes")),
        "remaining_minutes": _num(row.get("remaining_minutes")),
        "last_updated": _num(row.get("last_updated")),
        "commands": _loads(row.get("commands"), {}),
    }


def _encode_child(partial: dict) -> dict:
    """Pola dziecka -> `data` wiersza Appwrite (JSON jako tekst, int/float)."""
    out = {}
    for k, v in partial.items():
        if k in ("weekly_limits", "commands", "devices"):
            out[k] = json.dumps(v if v is not None else {}, ensure_ascii=False)
        elif k in ("daily_limit_minutes", "last_updated"):
            out[k] = int(v or 0)
        elif k in ("today_used_minutes", "remaining_minutes"):
            out[k] = float(v or 0)
        else:
            out[k] = v
    return out


def _child_row_to_state(row: dict) -> dict:
    row = _norm_child(row)
    return {
        "daily_limit_minutes": row["daily_limit_minutes"],
        "weekly_limits": row["weekly_limits"],
        "today_used_minutes": row["today_used_minutes"],
        "remaining_minutes": row["remaining_minutes"],
        "last_updated": row["last_updated"],
        "role": row["role"],
        "display_name": row["display_name"],
        "child_id": row["child_id"],
        "devices": row["devices"],
    }


def _child_id(device_id: str) -> str:
    return S.row_id_for_device(device_id)


def current_child_id() -> str:
    """ID dziecka (grupy urządzeń) dla TEGO konta: `child_id` z lokalnej
    mapy kont, a jeśli go nie ma - nazwa urządzenia (każde urządzenie =
    osobne dziecko, jak w wersjach sprzed grup)."""
    device_id, _role, _name = _current_identity()
    try:
        sid = windows_accounts.get_current_sid()
        acc = accounts_store.get_account(sid) if sid else None
        cid = ((acc or {}).get("child_id") or "").strip()
        if cid:
            return cid
    except Exception:
        pass
    return device_id


# ---------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------

def new_child_id() -> str:
    """Nowe, stabilne ID dziecka (grupy urządzeń)."""
    import uuid
    return "c" + uuid.uuid4().hex[:16]


def _write_grouping(row_id: str, child_id: str, devices: list,
                    extra: dict = None) -> bool:
    if not has_child_columns():
        return False
    patch = dict(extra or {})
    patch["child_id"] = child_id
    patch["devices"] = devices
    return _patch_row(S.T_CHILDREN, row_id, _encode_child(patch))


def create_child(name: str, device_id: str = "") -> str:
    """Tworzy DZIECKO (jeden wiersz `children`, wspólny limit/czas).

    `device_id` to opcjonalne pierwsze urządzenie przypinane od razu do
    dziecka (np. ten komputer). Zwraca child_id albo "" przy błędzie.
    """
    name = (name or "").strip()
    if not name or not is_configured():
        return ""
    if not has_child_columns():
        return ""
    cid = new_child_id()
    devices = [{"device_id": device_id, "name": name}] if device_id else []
    row = _encode_child({
        "device_id": cid,
        "child_id": cid,
        "devices": devices,
        "display_name": name,
        "role": "child",
        "daily_limit_minutes": 0,
        "weekly_limits": {},
        "today_used_minutes": 0.0,
        "remaining_minutes": 0.0,
        "last_updated": int(time.time()),
    })
    if not _upsert_row(S.T_CHILDREN, _child_id(cid), row):
        return ""
    _init_commands(cid)
    return cid


def attach_device_to_child(child_id: str, device_id: str, name: str = "") -> bool:
    """Dopisuje urządzenie do istniejącego dziecka (bez duplikatów)."""
    child_id = (child_id or "").strip()
    device_id = (device_id or "").strip()
    if not child_id or not device_id or not is_configured():
        return False
    ok, row = _get_row(S.T_CHILDREN, _child_id(child_id))
    if not ok or not row:
        return False
    devices = _norm_devices(row.get("devices"), row.get("device_id") or "",
                            row.get("display_name") or "")
    if any(d["device_id"] == device_id for d in devices):
        return True
    devices.append({"device_id": device_id, "name": (name or device_id).strip() or device_id})
    return _write_grouping(_child_id(child_id), child_id, devices)


def remove_device_from_child(child_id: str, device_id: str) -> bool:
    child_id = (child_id or "").strip()
    device_id = (device_id or "").strip()
    if not child_id or not device_id or not is_configured():
        return False
    ok, row = _get_row(S.T_CHILDREN, _child_id(child_id))
    if not ok or not row:
        return False
    devices = [d for d in _norm_devices(row.get("devices"), row.get("device_id") or "",
                                        row.get("display_name") or "")
               if d["device_id"] != device_id]
    return _write_grouping(_child_id(child_id), child_id, devices)


def merge_children(child_ids: list, target_child_id: str = "", name: str = "") -> str:
    """KONWERSJA STARYCH DANYCH: scala kilka "dzieci" (w rzeczywistości
    osobnych urządzeń) w jedno dziecko ze wspólnym limitem.

    Limity/czas bierze z pierwszego wpisu z listy (albo z `target_child_id`),
    urządzenia ze wszystkich scalanych wpisów trafiają do pola `devices`,
    a zbędne wiersze są usuwane. Zwraca child_id scalonego dziecka albo "".
    """
    if not is_configured():
        return ""
    ids = [c.strip() for c in (child_ids or []) if (c or "").strip()]
    target = (target_child_id or "").strip() or (ids[0] if ids else "")
    if not target:
        return ""
    ok, target_row = _get_row(S.T_CHILDREN, _child_id(target))
    if not ok:
        return ""
    if not target_row:
        # Cel jeszcze nie istnieje - tworzymy go z podaną nazwą.
        target = create_child(name or target)
        if not target:
            return ""
        ok, target_row = _get_row(S.T_CHILDREN, _child_id(target))
        if not ok or not target_row:
            return ""

    devices = _norm_devices(target_row.get("devices"), target_row.get("device_id") or "",
                            target_row.get("display_name") or "")
    seen = {d["device_id"] for d in devices}
    to_delete = []
    for cid in ids:
        if cid == target:
            continue
        ok, row = _get_row(S.T_CHILDREN, _child_id(cid))
        if not ok or not row:
            continue
        for dev in _norm_devices(row.get("devices"), row.get("device_id") or "",
                                 row.get("display_name") or ""):
            if dev["device_id"] not in seen:
                seen.add(dev["device_id"])
                devices.append(dev)
        to_delete.append(cid)

    extra = {"display_name": name.strip()} if name else None
    if not _write_grouping(_child_id(target), target, devices, extra=extra):
        return ""
    for cid in to_delete:
        _delete_row(S.T_CHILDREN, _child_id(cid))
    return target


def has_child_columns() -> bool:
    """Czy w istniejącej bazie są już kolumny `child_id` i `devices`?

    Kreator połączenia (appwrite_local_oauth._setup_schema) dodaje brakujące
    kolumny sam, więc panel może sprawdzić i pokazać przycisk naprawy.
    """
    if not is_configured():
        return True
    global _child_columns_cache
    if _child_columns_cache is not None:
        return _child_columns_cache
    device_id, _role, _name = _current_identity()
    ok, row = _get_row(S.T_CHILDREN, _child_id(device_id))
    if not ok or not isinstance(row, dict):
        return False
    _child_columns_cache = "child_id" in row and "devices" in row
    return _child_columns_cache


def check_device_exists(project_url: str, device_id: str, strict: bool = False) -> bool:
    """`project_url` zostaje w sygnaturze dla zgodności z wywołaniami z
    onboarding.py/tray_app.py - baza jest zawsze brana z zapisanego configu.
    W trybie strict błąd zapytania jest zgłaszany zamiast udawać, że nazwa
    urządzenia jest wolna."""
    ok, row = _get_row(S.T_CHILDREN, _child_id(device_id))
    if strict and not ok:
        raise RuntimeError(f"Appwrite device check failed: {row}")
    return bool(ok and row)


def list_children() -> tuple:
    ok, rows = _list_rows(S.T_CHILDREN)
    if not ok or not isinstance(rows, list):
        return ok, {}
    out = {}
    for row in rows:
        flat = _norm_child(row)
        if not flat["device_id"] and not flat["child_id"]:
            continue
        state = _child_row_to_state(row)
        # Klucz = DZIECKO (child_id), nie pojedyncze urządzenie: jedno
        # dziecko może mieć kilka urządzeń (pole `devices`). Dla starych
        # wierszy child_id == device_id, więc klucze się nie zmieniają.
        key = flat["child_id"] or flat["device_id"]
        # Panel rodzica (tray_app.gather_children) czyta dev["state"] i dev["commands"],
        # lista urządzeń czyta płaskie klucze - dajemy oba.
        out[key] = {**state, "state": state, "commands": flat["commands"]}
    return True, out


list_devices = list_children


def get_device_state(device_id: str) -> dict:
    ok, row = _get_row(S.T_CHILDREN, _child_id(device_id))
    if ok and row:
        return _child_row_to_state(row)
    return {}


_cmd_lock = threading.RLock()


def _merge_commands(current: dict, command: dict) -> dict:
    """Scala nowe polecenie z tym, co już czeka na dziecko.

    add_minutes/remove_minutes są SUMOWANE (z wzajemnym skompensowaniem),
    a nie nadpisywane: wcześniej dwa szybkie kliknięcia „+15” zostawiały
    w bazie tylko jedno „+15”, a „+15” i „-15” potrafiły się złożyć w
    jedno z nich (albo zniknąć) - panel pokazywał wtedy coś innego niż
    rodzic kliknął."""
    merged = dict(current or {})
    cmd = dict(command or {})
    add_delta = int(cmd.pop("add_minutes", 0) or 0)
    rem_delta = int(cmd.pop("remove_minutes", 0) or 0)
    if add_delta or rem_delta:
        pend_add = int(merged.get("add_minutes") or 0)
        pend_rem = int(merged.get("remove_minutes") or 0)
        net = (pend_add + max(0, add_delta)) - (pend_rem + max(0, rem_delta))
        if net > 0:
            merged["add_minutes"] = net
            merged["remove_minutes"] = 0
        elif net < 0:
            merged["add_minutes"] = 0
            merged["remove_minutes"] = -net
        else:
            merged["add_minutes"] = 0
            merged["remove_minutes"] = 0
    merged.update(cmd)
    return merged


def send_command_to_device(device_id: str, command: dict) -> bool:
    """Merguje `command` do istniejącego słownika `commands` (odczyt -> zmiana
    -> zapis; Appwrite nie scala pól JSON po stronie serwera)."""
    rid = _child_id(device_id)
    with _cmd_lock:
        ok, row = _get_row(S.T_CHILDREN, rid)
        if not ok:
            return False
        current = _norm_child(row)["commands"] if row else {}
        current = _merge_commands(current, command)
        return _upsert_row(S.T_CHILDREN, rid,
                           _encode_child({"device_id": device_id, "commands": current}))


send_command_to_child = send_command_to_device


def rename_child(old_id: str, new_id: str) -> bool:
    if not is_configured():
        return True
    if not old_id or not new_id or old_id == new_id:
        return True
    ok, row = _get_row(S.T_CHILDREN, _child_id(old_id))
    if not ok:
        print(f"[Appwrite] Nie udało się zmienić nazwy {old_id} -> {new_id}")
        return False
    if not row:
        return True          # nie było wpisu - nic do przeniesienia
    # $id wiersza wynika z device_id, więc zmiana nazwy = kopia pod nowym $id
    # + skasowanie starego wiersza (nic nie ginie: limit, stan, komendy).
    data = {k: row.get(k) for _kind, k, _p in S.SCHEMA[S.T_CHILDREN] if row.get(k) is not None}
    data["device_id"] = new_id
    st, _ = _call3(None, "POST", _rows_path(S.T_CHILDREN),
                   {"rowId": _child_id(new_id), "data": data})
    if not (200 <= st < 300):
        print(f"[Appwrite] Nie udało się zmienić nazwy {old_id} -> {new_id}")
        return False
    _delete_row(S.T_CHILDREN, _child_id(old_id))
    return True


def delete_device(device_id: str) -> bool:
    """Usuwa wpis dziecka z tabeli `children` (wraz z jego `commands`).

    NAPRAWA: zmiana roli dziecko -> rodzic (patrz tray_app.py/onboarding.py)
    nadpisywała rolę tylko lokalnie, a wiersz w bazie (z poprzednim limitem/
    pozostałym czasem) zostawał na zawsze i w apce rodzica na telefonie
    nadal wyglądał jak aktywne dziecko z odliczającym czasem."""
    if not device_id or not is_configured():
        return False
    return _delete_row(S.T_CHILDREN, _child_id(device_id))


def set_display_name(device_id: str, display_name: str) -> bool:
    if not device_id or not is_configured():
        return False
    return _patch_row(S.T_CHILDREN, _child_id(device_id), {"display_name": display_name})


def sync_all_local_children() -> bool:
    """Dodaje do bazy każde dziecko skonfigurowane lokalnie (np. w kreatorze
    początkowym), którego jeszcze tam nie ma. Zwraca True, gdy WSZYSTKIE
    lokalne dzieci są już w bazie (albo nie ma czego dodawać) - False, gdy
    któreś się nie udało (brak sieci, błąd bazy) i trzeba spróbować jeszcze
    raz. Błędy są zapisywane w app_debug.log."""
    if not is_configured():
        return False
    if _current_identity()[1] == "child":
        return True      # dziecko zakłada tylko własny wiersz (push_state); resztę robi konto rodzica
    import accounts_store as _accounts_store
    import paths as _paths

    all_ok = True
    for child in _accounts_store.list_children():
        device_id = child.get("device_id")
        sid = child.get("sid")
        if not device_id or not sid:
            continue

        ok, existing = _get_row(S.T_CHILDREN, _child_id(device_id))
        if not ok:
            all_ok = False
            debug_log.log("appwrite_client.sync_all_local_children", detail=f"GET {device_id}: {existing}")
            continue
        if existing:
            continue  # już jest w bazie

        profile_path = _paths.profile_file_for_sid(sid)
        local_data = {}
        if os.path.exists(profile_path):
            try:
                with open(profile_path, "r", encoding="utf-8") as f:
                    local_data = json.load(f)
            except Exception:
                local_data = {}

        # Dziecko, które jeszcze nigdy nie uruchomiło aplikacji, nie ma pliku
        # profilu - wtedy bierzemy domyślne limity, a nie 0 minut (inaczej
        # w Panelu Rodzica wyglądałoby na zablokowane do pierwszego logowania).
        if not local_data:
            import config_manager as _cm
            local_data = {
                "daily_limit_minutes": _cm.DEFAULT_CONFIG["daily_limit_minutes"],
                "weekly_limits": dict(_cm.DEFAULT_CONFIG["weekly_limits"]),
            }
        daily_limit = local_data.get("daily_limit_minutes", 0)
        remaining = local_data.get(
            "today_remaining_minutes",
            max(0.0, daily_limit + local_data.get("today_extra_minutes", 0)
                - local_data.get("today_used_minutes", 0.0)),
        )
        used = local_data.get("today_used_minutes", 0.0)
        row = _encode_child({
            "device_id": device_id,
            "daily_limit_minutes": daily_limit,
            "weekly_limits": local_data.get("weekly_limits", {}),
            "today_used_minutes": round(float(used), 1),
            "remaining_minutes": round(max(0.0, float(remaining)), 1),
            "last_updated": int(time.time()),
            "role": "child",
            "display_name": child.get("display_name") or device_id,
        })
        if _upsert_row(S.T_CHILDREN, _child_id(device_id), row):
            _init_commands(device_id)
            print(f"[Appwrite] Utworzono i zsynchronizowano nowy wpis dziecka: {device_id}")
        else:
            all_ok = False
            debug_log.log("appwrite_client.sync_all_local_children", detail=f"upsert {device_id} nieudany")
    return all_ok


def send_time_request() -> tuple:
    cfg = _load_config()
    device_id, role, _ = _current_identity()
    if not cfg.get("project_url"):
        return False, "Brak adresu bazy danych Appwrite"
    if not device_id:
        return False, "Brak nazwy urządzenia"
    ok = _upsert_row(
        S.T_TIME_REQUESTS, _child_id(device_id),
        {"device_id": device_id, "status": "pending", "timestamp": int(time.time())},
    )
    return (True, "Prosba wyslana do rodzica!") if ok else (False, "Blad wysylania prosby")


def send_time_request_async(on_result=None):
    def _run():
        ok, msg = send_time_request()
        if on_result:
            on_result(ok, msg)
    threading.Thread(target=_run, daemon=True).start()


# NAPRAWA (oszczędzanie internetu): push_state() wysyłała pełne zapytanie
# REST za KAŻDYM razem gdy była wołana z pętli synchronizacji w
# appwrite_client.start_sync - czyli co `state_interval` sekund, 24 godziny na
# dobę, NIEZALEŻNIE od tego, czy stan dziecka faktycznie się zmienił (ekran
# zablokowany, dziecko śpi, komputer bezczynny). Teraz porównujemy wiersz
# (bez znacznika czasu) z ostatnio FAKTYCZNIE wysłanym i pomijamy zapytanie,
# jeśli jest identyczny - chyba że minęło już STATE_HEARTBEAT_S od ostatniego
# wysłania (żeby last_updated w bazie / Panelu Rodzica nie wyglądał na
# "martwe" urządzenie), albo wywołanie jest wymuszone (force=True, patrz
# push_state_now() niżej).
STATE_HEARTBEAT_S = 900      # nic się nie zmieniło -> sygnał życia co 15 min
_child_columns_cache = None

_last_pushed_row = None
_last_pushed_at = 0.0
# Pushes (pętla synchronizacji i push_state_now z wątku tła) nie mogą się
# przeplatać - inaczej starszy stan mógł nadpisać nowszy.
_push_lock = threading.RLock()


def _state_row(config_mgr, child_id, device_id, role, display_name) -> dict:
    return {
        # Wiersz należy do DZIECKA (child_id), a `devices` mówi, które
        # urządzenie go utrzymuje. Przy starych danych child_id == device_id.
        "device_id": child_id,
        "child_id": child_id,
        "devices": [{"device_id": device_id, "name": display_name}],
        "daily_limit_minutes": config_mgr.get("daily_limit_minutes", 0),
        "weekly_limits": config_mgr.get_weekly_limits(),
        "today_used_minutes": round(config_mgr.get_used_minutes(), 1),
        "remaining_minutes": round(max(0.0, config_mgr.get_remaining_minutes()), 1),
        "role": role,
        "display_name": display_name,
    }


def push_state(config_mgr, force: bool = False):
    """Wysyła stan dziecka do bazy. Oszczędność danych: zapytanie idzie tylko
    przy zmianie (albo co STATE_HEARTBEAT_S jako sygnał życia), a PATCH niesie
    TYLKO zmienione pola (zwykle sam czas) + znacznik czasu, zamiast całego
    wiersza z limitami tygodniowymi i nazwą."""
    global _last_pushed_row, _last_pushed_at
    if not is_configured():
        return
    with _push_lock:
        device_id, role, display_name = _current_identity()
        if role != "child":
            return          # rodzic i konto pominięte nie wysyłają stanu czasu
        # Wiersz, do którego piszemy, to DZIECKO (grupa urządzeń), a nie to
        # konkretne urządzenie: limit i czas są wspólne dla całego dziecka.
        grouped = has_child_columns()
        child_id = (current_child_id() or device_id) if grouped else device_id
        row = _state_row(config_mgr, child_id, device_id, role, display_name)
        if not grouped:
            row.pop("child_id", None)
            row.pop("devices", None)
        now = time.time()
        if not force and row == _last_pushed_row and (now - _last_pushed_at) < STATE_HEARTBEAT_S:
            return
        if _last_pushed_row is None or force:
            changed = dict(row)                                        # pierwszy raz / wymuszony: pełny stan
        else:
            changed = {k: v for k, v in row.items() if _last_pushed_row.get(k) != v}
        changed["last_updated"] = int(now)
        full = _encode_child(dict(row, last_updated=int(now)))
        if _upsert_row(S.T_CHILDREN, _child_id(child_id), _encode_child(changed), create_data=full):
            _last_pushed_row = row
            _last_pushed_at = now


def push_state_now(config_mgr):
    """Wymuszony, NATYCHMIASTOWY push stanu do bazy - poza normalnym
    interwałem pętli synchronizacji i pomijając odfiltrowywanie
    niezmienionego stanu (patrz push_state() wyżej). Działa w tle (nie
    blokuje UI)."""
    if not is_configured():
        return

    def _run():
        try:
            push_state(config_mgr, force=True)
        except Exception as e:
            print(f"[Appwrite] Blad natychmiastowego push stanu: {e}")

    threading.Thread(target=_run, daemon=True, name="AppwriteForcePush").start()


def _apply_commands(config_mgr, timer) -> bool:
    if not is_configured():
        return False
    device_id, role, _ = _current_identity()
    if role != "child":
        return False

    if (not getattr(paths, "IS_WINDOWS", True)
            and getattr(paths, "USES_SHARED_CONFIG", False)
            and _direct.get_mode() == "broker"):
        # Linux: komendy rodzica aplikuje sam broker (pobiera wiersz,
        # zmienia profil roota i zeruje wykonane pola). Proces dziecka nie
        # ma PIN-u i nie może sam zmieniać profilu.
        try:
            res = broker_client.profile_apply_cloud()
        except Exception as e:
            print(f"[Appwrite] Blad pobierania komend z chmury: {e}")
            return False
        applied = res.get("applied") or {}
        if applied:
            try:
                timer.reset_warnings()
            except Exception:
                pass
            try:
                config_mgr.load()
            except Exception:
                pass
        device_locked = res.get("device_locked")
        if device_locked is True:
            print("[Appwrite] Komenda: zablokuj urzadzenie")
            timer.remote_lock()
        elif device_locked is False:
            timer.remote_unlock()
        return bool(res.get("changed"))

    ok, row = _get_row(S.T_CHILDREN, _child_id(device_id))
    if not ok or not row:
        return False
    cmd = _norm_child(row)["commands"]
    if not cmd:
        return False

    changed = False
    remaining_cmd = dict(cmd)

    add = int(cmd.get("add_minutes") or 0)
    if add > 0:
        print(f"[Appwrite] Komenda: dodaj {add} minut")
        config_mgr.add_extra_minutes(add)
        timer.reset_warnings()
        remaining_cmd["add_minutes"] = 0
        changed = True

    remove = int(cmd.get("remove_minutes") or 0)
    if remove > 0:
        print(f"[Appwrite] Komenda: usun {remove} minut")
        config_mgr.remove_minutes(remove)
        timer.reset_warnings()
        remaining_cmd["remove_minutes"] = 0
        changed = True

    new_limit = cmd.get("set_daily_limit")
    if new_limit is not None and int(new_limit) >= 0:
        print(f"[Appwrite] Komenda: ustaw limit {new_limit} min")
        config_mgr.set_daily_limit(int(new_limit))
        timer.reset_warnings()
        remaining_cmd["set_daily_limit"] = -1
        changed = True

    weekly_cmd = cmd.get("weekly_limits")
    if isinstance(weekly_cmd, dict) and weekly_cmd:
        print(f"[Appwrite] Komenda: ustaw limity tygodniowe {weekly_cmd}")
        config_mgr.set_weekly_limits(weekly_cmd)
        timer.reset_warnings()
        remaining_cmd["weekly_limits"] = {}
        changed = True

    device_locked = cmd.get("device_locked")
    if device_locked is True:
        print("[Appwrite] Komenda: zablokuj urzadzenie")
        timer.remote_lock()
    elif device_locked is False:
        timer.remote_unlock()

    if changed:
        # Przed wyzerowaniem zastosowanych pól czytamy wiersz ponownie:
        # rodzic mógł w międzyczasie dorzucić kolejne „+/-”, których nie
        # wolno zgubić. Odejmujemy tylko to, co faktycznie zastosowaliśmy.
        clear = remaining_cmd
        ok2, row2 = _get_row(S.T_CHILDREN, _child_id(device_id))
        if ok2 and row2:
            cur = _norm_child(row2)["commands"]
            cur_add = max(0, int(cur.get("add_minutes") or 0))
            cur_rem = max(0, int(cur.get("remove_minutes") or 0))
            net = max(0, cur_add - add) - max(0, cur_rem - remove)
            clear = dict(cur)
            if net > 0:
                clear["add_minutes"] = net
                clear["remove_minutes"] = 0
            elif net < 0:
                clear["add_minutes"] = 0
                clear["remove_minutes"] = -net
            else:
                clear["add_minutes"] = 0
                clear["remove_minutes"] = 0
            # limitów nie ruszamy, jeśli w międzyczasie przyszło nowe polecenie
            if (new_limit is not None and int(new_limit) >= 0
                    and cur.get("set_daily_limit") == cmd.get("set_daily_limit")):
                clear["set_daily_limit"] = -1
            if (isinstance(weekly_cmd, dict) and weekly_cmd
                    and cur.get("weekly_limits") == weekly_cmd):
                clear["weekly_limits"] = {}
        _patch_row(S.T_CHILDREN, _child_id(device_id), _encode_child({"commands": clear}))
    return changed


def _init_commands(device_id):
    """Tworzy wiersz dziecka z domyślnymi komendami TYLKO gdy go jeszcze nie
    ma. (Wcześniej każdy start aplikacji nadpisywał komendy domyślnymi -
    m.in. zdejmował zdalną blokadę po ponownym uruchomieniu komputera.)"""
    rid = _child_id(device_id)
    ok, row = _get_row(S.T_CHILDREN, rid)
    if ok and not row:
        _call3(None, "POST", _rows_path(S.T_CHILDREN), {"rowId": rid, "data": _encode_child(
            {"device_id": device_id, "commands": dict(S.DEFAULT_COMMANDS)})})


def _process_new_facts() -> bool:
    if not is_configured():
        return False
    _, role, _ = _current_identity()
    if role != "parent":
        return False

    ok, data = _list_rows(S.T_NEW_FACTS)
    if not ok or not isinstance(data, list) or not data:
        return False

    import fun_facts
    changed = False
    for row in data:
        text = (row.get("text") or "").strip()
        child_id = (row.get("child_id") or "").strip()
        action = (row.get("action") or "add").strip().lower()
        if text and action == "delete":
            # Polecenie "usuń ciekawostkę" z telefonu: action='delete' +
            # tresc ciekawostki w `text` (opcjonalnie child_id, gdy
            # ciekawostka byla przypisana tylko jednemu dziecku).
            print(f"[Appwrite] Polecenie usuniecia ciekawostki z bazy: {text}")
            fun_facts.remove_parent_fact(text, child_id)
            changed = True
        elif text and action == "add":
            print(f"[Appwrite] Nowa ciekawostka z bazy (np. z apki mobilnej): {text}")
            fun_facts.add_parent_fact(text, child_id)
            changed = True
        elif text:
            print(f"[Appwrite] Nieznana wartosc action={action!r} w new_facts - pomijam wiersz: {text}")
        if row.get("$id"):
            _delete_row(S.T_NEW_FACTS, row["$id"])
    return changed


def _sync_fun_facts():
    if not is_configured():
        return
    _, role, _ = _current_identity()
    if role != "parent":
        return

    import fun_facts

    local = fun_facts.get_settings()
    local_updated_at = local["updated_at"]

    ok_req, req_row = _get_row(S.T_FACTS_REQUEST, S.SINGLETON_ID)
    req_row = req_row if (ok_req and isinstance(req_row, dict)) else {}
    if req_row.get("pending"):
        _push_fun_facts(local, local_updated_at)
        _upsert_row(S.T_FACTS_REQUEST, S.SINGLETON_ID,
                    {"pending": False, "answered_at": int(time.time())})
        return

    ok_remote, remote_row = _get_row(S.T_FACTS_SYNC, S.SINGLETON_ID)
    if not ok_remote:
        return
    remote_row = remote_row or {}

    if not remote_row or int(remote_row.get("updated_at") or 0) == 0:
        _push_fun_facts(local, local_updated_at)
        return

    remote_updated_at = int(remote_row.get("updated_at") or 0)

    if remote_updated_at > local_updated_at:
        facts = _loads(remote_row.get("facts"), [])
        print(f"[Appwrite] Nowsza lista ciekawostek z telefonu (updated_at={remote_updated_at}) - zastepuje lokalna.")
        fun_facts.replace_all_facts(
            bool(remote_row.get("enabled", local["enabled"])),
            bool(remote_row.get("default_enabled", local["default_enabled"])),
            facts,
            remote_updated_at,
        )
    elif local_updated_at > remote_updated_at:
        print(f"[Appwrite] Lokalna lista ciekawostek nowsza (updated_at={local_updated_at}) - wysylam do telefonu.")
        _push_fun_facts(local, local_updated_at)


def _pull_fun_facts():
    """Komputer DZIECKA tylko pobiera ustawienia ciekawostek (wlacz/wylacz,
    domyslne wlacz/wylacz, lista) z bazy, gdy sa nowsze niz lokalne."""
    if not is_configured():
        return
    _, role, _ = _current_identity()
    if role != "child":
        return
    import fun_facts
    ok, row = _get_row(S.T_FACTS_SYNC, S.SINGLETON_ID)
    if not ok or not isinstance(row, dict):
        return
    remote_updated_at = int(row.get("updated_at") or 0)
    local = fun_facts.get_settings()
    if remote_updated_at > local["updated_at"]:
        fun_facts.replace_all_facts(
            bool(row.get("enabled", local["enabled"])),
            bool(row.get("default_enabled", local["default_enabled"])),
            _loads(row.get("facts"), []),
            remote_updated_at,
        )


def sync_fun_facts_now():
    """Natychmiastowa synchronizacja ciekawostek w tle - wolana z Panelu
    Rodzica zaraz po zmianie (wlacz/wylacz, domyslne, dodaj, usun)."""
    if not is_configured():
        return

    def _run():
        try:
            _sync_fun_facts()
        except Exception as e:
            print(f"[Appwrite] Blad synchronizacji ciekawostek: {e}")

    threading.Thread(target=_run, daemon=True, name="AppwriteFactsSync").start()


def _push_fun_facts(local: dict, updated_at: int):
    _upsert_row(
        S.T_FACTS_SYNC, S.SINGLETON_ID,
        {
            "enabled": bool(local["enabled"]),
            "default_enabled": bool(local["default_enabled"]),
            "facts": json.dumps(local["parent_facts"], ensure_ascii=False),
            "updated_at": int(updated_at),
        },
    )


def migrate(old_cfg: dict, new_cfg: dict) -> dict:
    """Kopiuje dane (children/fun_facts) ze STAREJ bazy do NOWEJ, wołane przez
    appwrite_wizard.py przy zmianie połączenia z poziomu Panelu Rodzica. Obie
    strony rozmawiają własną sesją, przez JAWNIE podane configi (`_call3(cfg,
    ...)`), a nie przez config zapisany na dysku - ten w tym momencie wciąż
    wskazuje starą bazę (`commit_config(new_cfg)` woła się dopiero PO udanej
    migracji, patrz tray_app.py). Nigdy nie kasuje starej bazy (to trzeba
    zrobić ręcznie w konsoli Appwrite, jeśli już niepotrzebna) - zwraca
    `wiped=False` zawsze, zachowane jako pole tylko dla zgodności z dawnym UI."""
    if _direct.get_mode() == "broker":
        # Sekrety starej bazy ma tylko broker - kopię wykonuje on (przekazujemy
        # mu wyłącznie sesję NOWEJ bazy, którą kreator i tak właśnie dostał).
        return broker_client.aw_migrate(new_cfg.get("provision_handle", ""))
    if not _cfg_ready(old_cfg):
        return {"stage": "read", "ok": True, "wiped": False}  # nic do skopiowania

    old_cfg = dict(old_cfg)
    new_cfg = dict(new_cfg)
    # Wynik kreatora trzyma sesję zagnieżdżoną w "session" - spłaszczamy do
    # tych samych pól, których używa zapisany config.
    sess = new_cfg.get("session") or {}
    for k in _direct.SECRET_FIELDS:
        if k in sess:
            new_cfg[k] = sess[k]
    old_cfg["database_id"] = old_cfg.get("database_id") or S.DATABASE_ID
    new_cfg["database_id"] = new_cfg.get("database_id") or S.DATABASE_ID
    if not _cfg_ready(new_cfg):
        return {"stage": "write", "ok": False, "wiped": False}

    ok, children = _list_rows(S.T_CHILDREN, old_cfg)
    if not ok:
        return {"stage": "read", "ok": False, "wiped": False}

    try:
        for row in children or []:
            did = row.get("device_id")
            if not did:
                continue
            data = {k: row.get(k) for _kind, k, _p in S.SCHEMA[S.T_CHILDREN] if row.get(k) is not None}
            if not _upsert_row(S.T_CHILDREN, _child_id(did), data, new_cfg):
                return {"stage": "write", "ok": False, "wiped": False}
        ok2, facts = _get_row(S.T_FACTS_SYNC, S.SINGLETON_ID, old_cfg)
        if ok2 and facts:
            data = {k: facts.get(k) for _kind, k, _p in S.SCHEMA[S.T_FACTS_SYNC] if facts.get(k) is not None}
            _upsert_row(S.T_FACTS_SYNC, S.SINGLETON_ID, data, new_cfg)
    except Exception:
        return {"stage": "write", "ok": False, "wiped": False}

    return {"stage": "done", "ok": True, "wiped": False}


# ---------------------------------------------------------------------
# Appwrite Realtime - natychmiastowe komendy, BEZ odpytywania REST jako
# zapasowej opcji
# ---------------------------------------------------------------------
#
# Realtime działa jak „dzwonek”: mówi pętli synchronizacji, że w bazie
# coś się zmieniło (np. rodzic dodał minuty), a dane pobierają/zapisują
# te same, sprawdzone funkcje REST co wcześniej. Gdy Realtime jest
# rozłączony, pętla NIE odpytuje bazy przez REST - czeka, aż
# RealtimeListener (appwrite_realtime.py) sam się połączy ponownie
# (stały krótki odstęp - RECONNECT_INTERVAL_S). Po ponownym połączeniu
# komendy sprawdzane są natychmiast.

# Gdy Realtime jest połączony, i tak co tyle sekund (15 min - po ponownym
# połączeniu zaległości nadrabiamy od razu) robimy „siatkę
# bezpieczeństwa” (na wypadek zgubionego zdarzenia) - to NIE jest
# odpytywanie zamiast Realtime, tylko dodatkowe zabezpieczenie na
# aktywnym połączeniu.
REALTIME_SAFETY_POLL_S = 900
# Gdy Realtime jest rozłączony, odpytujemy bazę REST co tyle sekund jako
# fallback (żeby komendy i stan nadal się synchronizowały bez WebSocket).
REALTIME_FALLBACK_POLL_S = 5
FACTS_PULL_EVERY_S = 6 * 3600     # ciekawostki: normalnie przychodzą zdarzeniem, to tylko zabezpieczenie
PLAY_PUSH_INTERVAL_S = 120        # jak często dziecko wysyła zmieniający się stan (czas) podczas gry
_facts_dirty = True               # przyszło zdarzenie o ciekawostkach (albo start) -> pobierz

_wake = threading.Event()          # ustawiany przez Realtime -> pętla robi sync natychmiast
_rt = None                         # RealtimeListener
_rt_sig = None                     # (project_url, project_id, database_id, device_id, role) dla którego działa _rt
_last_cmd_seen = None              # ostatnio widziane `commands` własnego wiersza (surowy tekst)
_children_listeners = []           # funkcje fn(device_id, record, type) - dla Panelu Rodzica
_listeners_lock = threading.Lock()


def is_realtime_connected() -> bool:
    return _rt is not None and _rt.connected


def add_children_listener(fn):
    """Panel Rodzica: fn(device_id, record, event_type) wołane z wątku
    Realtime przy każdej zmianie w tabeli `children` (stan dziecka,
    komendy, blokada). `record` ma `commands`/`weekly_limits` jako słowniki.
    Zwraca fn - do przekazania w remove_children_listener."""
    with _listeners_lock:
        if fn not in _children_listeners:
            _children_listeners.append(fn)
    return fn


def remove_children_listener(fn):
    with _listeners_lock:
        if fn in _children_listeners:
            _children_listeners.remove(fn)


def _rt_tables(role: str) -> list:
    if role == "parent":
        return [S.T_CHILDREN, S.T_NEW_FACTS, S.T_FACTS_SYNC, S.T_FACTS_REQUEST]
    if role == "child":
        return [S.T_CHILDREN, S.T_FACTS_SYNC]
    return []


def _on_rt_change(table, typ, rec, old):
    global _last_cmd_seen, _facts_dirty
    try:
        device_id, role, _ = _current_identity()
    except Exception:
        return
    if table == S.T_CHILDREN:
        row_id = (rec or {}).get("device_id")
        if role == "parent":
            norm = _norm_child(rec)
            with _listeners_lock:
                listeners = list(_children_listeners)
            for fn in listeners:
                try:
                    fn(row_id, norm, typ)
                except Exception:
                    pass
            return
        if row_id != device_id:
            return                       # zmiana cudzego wiersza (rodzeństwo)
        cmds = (rec or {}).get("commands") if typ != "DELETE" else None
        if typ == "UPDATE" and cmds is not None and cmds == _last_cmd_seen:
            return                       # nasz własny push_state - komendy bez zmian
        _last_cmd_seen = cmds
        _wake.set()
    elif table == S.T_NEW_FACTS:
        if role == "parent" and typ != "DELETE":   # skasowanie wiersza robimy sami
            _wake.set()
    elif table == S.T_FACTS_SYNC or (role == "parent" and table == S.T_FACTS_REQUEST):
        _facts_dirty = True
        _wake.set()


def _on_rt_status(connected: bool, reason: str):
    # Po (ponownym) połączeniu nadrób to, co mogło umknąć w czasie przerwy;
    # po rozłączeniu obudź pętlę, żeby od razu wróciła do oczekiwania.
    _wake.set()
    print(f"[Appwrite] Realtime: {'połączony' if connected else 'rozłączony'} {reason or ''}".strip())


class BrokerRealtime:
    """Realtime po stronie aplikacji: połączenie WebSocket z Appwrite trzyma
    BROKER (to on ma sesję), a aplikacja tylko dopytuje go „długim
    odpytywaniem” (aw_events) - broker odpowiada dopiero, gdy jest zdarzenie
    albo po ~25 s. Interfejs jak appwrite_realtime.RealtimeListener."""

    def __init__(self, on_change, on_status):
        self._on_change = on_change
        self._on_status = on_status
        self._stop = threading.Event()
        self._thread = None
        self.connected = False
        self.last_error = ""

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="AppwriteBrokerRT")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._set(False, "stopped")

    def _set(self, value: bool, reason: str = ""):
        changed = value != self.connected
        self.connected = value
        if not value and reason and reason != "stopped":
            self.last_error = reason
        if changed and self._on_status:
            try:
                self._on_status(value, reason)
            except Exception:
                pass

    def _run(self):
        since, epoch, known = 0, None, None
        while not self._stop.is_set():
            try:
                res = broker_client.aw_events(since, epoch, timeout=25, known=known)
            except Exception as e:                       # broker niedostępny
                self._set(False, f"{type(e).__name__}: {e}")
                self._stop.wait(3)
                continue
            if epoch is not None and res.get("epoch") != epoch:
                since = 0                                 # broker się zrestartował
            epoch = res.get("epoch")
            for ev in res.get("events") or []:
                since = max(since, ev.get("seq", 0))
                try:
                    self._on_change(ev.get("table"), ev.get("type"), ev.get("record") or {}, {})
                except Exception:
                    pass
            since = max(since, res.get("seq", since))
            known = bool(res.get("connected"))
            self._set(known, "" if known else res.get("error", ""))
            if not res.get("connected"):
                self._stop.wait(3)


def _make_realtime(role: str):
    if _direct.get_mode() == "broker":
        return BrokerRealtime(_on_rt_change, _on_rt_status)
    return appwrite_realtime.RealtimeListener(
        get_config=_ensure_session, tables=_rt_tables(role),
        on_change=_on_rt_change, on_status=_on_rt_status)


def _ensure_realtime(configured: bool):
    """Startuje / restartuje / zatrzymuje nasłuch Realtime zależnie od
    konfiguracji (zmiana projektu, roli lub urządzenia = nowe połączenie)."""
    global _rt, _rt_sig
    if not configured:
        if _rt is not None:
            _rt.stop()
            _rt, _rt_sig = None, None
        return
    cfg = _load_config()
    device_id, role, _ = _current_identity()
    if role == "skipped":
        # Konto pominiete: zadnego nasluchu, zadnego ruchu w sieci.
        if _rt is not None:
            _rt.stop()
            _rt, _rt_sig = None, None
        return
    sig = (cfg.get("project_url"), cfg.get("project_id"), cfg.get("database_id"), device_id, role)
    if _rt is not None and sig == _rt_sig:
        return
    if _rt is not None:
        _rt.stop()
    _rt = _make_realtime(role)
    _rt_sig = sig
    _rt.start()


def start_sync(config_mgr, timer, state_interval=PLAY_PUSH_INTERVAL_S):
    global _sync_thread, _running
    if _sync_thread is not None and _sync_thread.is_alive():
        return
    _running = True

    def _loop():
        global _facts_dirty
        last_state_push = 0
        last_cmd_check = 0
        last_rt_check = 0
        last_children_sync = 0.0
        last_alert_check = 0.0
        last_facts_pull = 0.0
        children_synced = False      # czy wszystkie lokalne dzieci są już w bazie
        was_configured = False

        def _maybe_init() -> bool:
            nonlocal was_configured, last_state_push
            configured_now = is_configured()
            if configured_now and not was_configured:
                device_id, role, _ = _current_identity()
                if role == "child":
                    _init_commands(device_id)
                try:
                    push_state(config_mgr, force=True)
                    last_state_push = time.time()
                except Exception as e:
                    print(f"[Appwrite] Blad pierwszego sync stanu: {e}")
                print("[Appwrite] Baza danych skonfigurowana - synchronizacja wystartowała")
            was_configured = configured_now
            return configured_now

        _maybe_init()

        while _running:
            now = time.time()
            configured_now = _maybe_init()

            # Realtime: start od razu, potem tylko co 15 s sprawdzamy, czy
            # konfiguracja się nie zmieniła (żeby nie czytać configu co sekundę).
            if _rt is None or now - last_rt_check >= 15:
                try:
                    _ensure_realtime(configured_now)
                except Exception as e:
                    print(f"[Appwrite] Blad startu Realtime: {e}")
                last_rt_check = now

            if now - last_state_push >= state_interval:
                try:
                    push_state(config_mgr)
                except Exception as e:
                    print(f"[Appwrite] Blad sync stanu: {e}")
                last_state_push = now
                children_synced = False   # co minutę sprawdzamy ponownie (nowe konta)

            # Dzieci dodane w kreatorze początkowym synchronizujemy OD RAZU po
            # skonfigurowaniu bazy i ponawiamy co 10 s, aż wszystkie będą w bazie.
            if configured_now and not children_synced and now - last_children_sync >= 10:
                last_children_sync = now
                try:
                    children_synced = bool(sync_all_local_children())
                except Exception as e:
                    debug_log.log("appwrite_client.start_sync/children", e)

            if configured_now and now - last_alert_check >= ALERT_CHECK_S:
                last_alert_check = now
                try:
                    check_connection_alert()
                except Exception as e:
                    debug_log.log("appwrite_client.start_sync/alert", e)

            # Zdarzenie z Realtime -> sprawdź komendy/ciekawostki NATYCHMIAST.
            if _wake.is_set():
                _wake.clear()
                last_cmd_check = 0

            # Fallback do odpytywania REST, gdy Realtime jest rozłączony:
            # wtedy pollingujemy częściej (REALTIME_FALLBACK_POLL_S), żeby
            # komendy i stan nadal się synchronizowały. Gdy Realtime działa,
            # sprawdzamy tylko co REALTIME_SAFETY_POLL_S (zabezpieczenie).
            poll_interval = (REALTIME_SAFETY_POLL_S if is_realtime_connected()
                             else REALTIME_FALLBACK_POLL_S)
            if now - last_cmd_check >= poll_interval:
                try:
                    applied = _apply_commands(config_mgr, timer)
                    if applied:
                        push_state(config_mgr, force=True)
                    _process_new_facts()
                    _sync_fun_facts()
                    if _facts_dirty or now - last_facts_pull >= FACTS_PULL_EVERY_S:
                        _pull_fun_facts()
                        _facts_dirty = False
                        last_facts_pull = now
                except Exception as e:
                    print(f"[Appwrite] Blad odbierania komend: {e}")
                last_cmd_check = now

            _wake.wait(1)     # śpi do 1 s, ale budzi się od razu na zdarzenie Realtime

    _sync_thread = threading.Thread(target=_loop, daemon=True, name="AppwriteSync")
    _sync_thread.start()
    print("[Appwrite] Synchronizacja uruchomiona")


def stop_sync():
    global _running, _rt, _rt_sig
    _running = False
    _wake.set()
    if _rt is not None:
        _rt.stop()
        _rt, _rt_sig = None, None


# ---------------------------------------------------------------------
# Zapis połączenia (wynik kreatora)
# ---------------------------------------------------------------------

def commit_connection(result: dict):
    """Zapisuje wynik kreatora. W aplikacji wynik niesie tylko uchwyt
    (`provision_handle`) - sesję, e-mail i hasło trzyma broker, który je
    szyfruje i przełącza się na nową bazę. Rzuca wyjątek przy porażce."""
    global _config
    if result.get("provision_handle"):
        broker_client.aw_commit_pending(result["provision_handle"])
        _config = None
        return
    import time as _t
    sess = result.get("session") or {}
    cfg = _direct.load_config()
    cfg.update({
        "project_url": (result.get("project_url") or "").strip().rstrip("/"),
        "project_id": (result.get("project_id") or "").strip(),
        "database_id": (result.get("database_id") or S.DATABASE_ID).strip(),
        "account_user_id": (result.get("account_user_id") or "").strip(),
        "connected_via": result.get("connected_via", "manual"),
        "connected_at": int(_t.time()),
    })
    cfg.update({k: sess.get(k) for k in _direct.SECRET_FIELDS})
    _direct.save_config(cfg)
    _config = None


def provision_manual(project_url: str, project_id: str, email: str, password: str,
                     keep_password: bool = False) -> dict:
    """Tryb ręczny kreatora: logowanie istniejącym użytkownikiem. W aplikacji
    robi to broker; wynik niesie uchwyt albo (tryb „direct”) komplet danych."""
    project_url = project_url.strip().rstrip("/")
    if _direct.get_mode() == "broker":
        got = broker_client.aw_provision_manual(project_url, project_id, email, password, S.DATABASE_ID,
                                                keep_password)
        return {"project_url": project_url, "project_id": project_id, "database_id": S.DATABASE_ID,
                "account_user_id": got["account_user_id"], "connected_via": "manual",
                "session_expires_at": got["session_expires_at"], "provision_handle": got["handle"]}
    got = _direct.provision_manual(project_url, project_id, email, password, keep_password)
    return {"project_url": project_url, "project_id": project_id, "database_id": S.DATABASE_ID,
            "account_user_id": got["account_user_id"], "connected_via": "manual",
            "session_expires_at": got["session_expires_at"],
            "session": {k: got.get(k) for k in _direct.SECRET_FIELDS}}


# ---------------------------------------------------------------------
# Powiadomienia o stanie połączenia
# ---------------------------------------------------------------------
#
# Odnawianie sesji robi broker po cichu. Człowieka trzeba zawiadomić tylko wtedy,
# gdy samo się nie uda (zmienione hasło, skasowany użytkownik, wygasła sesja bez
# hasła) albo gdy projekt jest wstrzymany. Powiadomienie idzie nie częściej niż
# raz na ALERT_REPEAT_S dla danego stanu - bez zasypywania.

ALERT_REPEAT_S = 24 * 3600
ALERT_CHECK_S = 6 * 3600
_alert_handler = None
_alert_sent = {}


def set_alert_handler(fn):
    """fn(title, message) - pokazuje powiadomienie (np. dymek przy ikonie w zasobniku)."""
    global _alert_handler
    _alert_handler = fn


def check_connection_alert(force: bool = False):
    """Sprawdza stan połączenia i, jeśli wymaga reakcji, wywołuje handler."""
    if _alert_handler is None or not is_configured():
        return None
    status = connection_status()
    state = status.get("state")
    if state not in ("expiring", "renewal_failed", "expired", "paused"):
        _alert_sent.clear()
        return None
    now = time.time()
    if not force and now - _alert_sent.get(state, 0) < ALERT_REPEAT_S:
        return state
    _alert_sent[state] = now
    import lang
    key = {"expiring": "conn_expiring", "renewal_failed": "conn_renewal_failed",
           "expired": "conn_expired", "paused": "conn_paused"}[state]
    try:
        _alert_handler(lang.t("conn_notify_title"), lang.t(key).format(days=status.get("days_left")))
    except Exception as e:
        debug_log.log("appwrite_client.check_connection_alert", e)
    return state


# ---------------------------------------------------------------------
# Funkcje Panelu Rodzica: operacje na bazie z dołączonym PIN-em
# ---------------------------------------------------------------------
# Tło synchronizacji (push_state, odbiór komend, ciekawostki dziecka) NIE niesie
# uprawnień rodzica, nawet gdy panel został wcześniej odblokowany PIN-em w tej
# samej sesji. Dołączamy PIN tylko w poniższych funkcjach (patrz broker_client.use_pin).

def _with_pin(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        with broker_client.use_pin():
            return fn(*a, **k)
    return wrapper


for _name in ("create_child", "attach_device_to_child", "remove_device_from_child", "merge_children",
              "check_device_exists", "list_children", "get_device_state", "send_command_to_device",
              "rename_child", "delete_device", "set_display_name", "sync_all_local_children",
              "_process_new_facts", "_sync_fun_facts", "migrate"):
    globals()[_name] = _with_pin(globals()[_name])
list_devices = list_children
send_command_to_child = send_command_to_device
