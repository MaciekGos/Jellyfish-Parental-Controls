"""
appwrite_schema.py - definicja bazy Appwrite (TablesDB) dla Jellyfisha.

Zastępuje dawne supabase_schema.py (SQL). W Appwrite nie ma SQL-a ani
polityk RLS, więc „schemat” to zwykłe dane Pythona: jedna baza, pięć tabel
o STAŁYCH identyfikatorach (nie trzeba ich nigdzie zapisywać w configu) i
uprawnienia na poziomie tabeli: każdy zalogowany użytkownik projektu
(`users`) może czytać i zapisywać - w modelu „jeden projekt = jedna rodzina”
to właściwy poziom izolacji (odpowiednik dawnego auth.role()='authenticated').

Appwrite nie ma typu JSON w kolumnach, więc pola, które w Supabase były
jsonb (`weekly_limits`, `commands`, `facts`), trzymamy jako tekst JSON
(kolumna string) - kodowanie/dekodowanie robi appwrite_client.py.

Identyfikatory wierszy:
  children, time_requests -> deterministyczne `row_id_for_device(device_id)`
                             (device_id może mieć znaki niedozwolone w $id)
  fun_facts_sync, fun_facts_request -> "1" (jeden wiersz)
  new_facts -> losowe ($id = unique())
Kolumna `device_id` jest zawsze zapisana też jako zwykłe pole, więc inny
klient (np. apka mobilna) nie musi znać funkcji skrótu - wystarczy wylistować
wiersze i odczytać `device_id`.
"""

import hashlib

DATABASE_ID = "jellyfish_pc"
DATABASE_NAME = "Jellyfish Parental Controls"

# Uprawnienia tabel: tylko zalogowani użytkownicy projektu.
PERMISSIONS = ['read("users")', 'create("users")', 'update("users")', 'delete("users")']

T_CHILDREN = "children"
T_FACTS_SYNC = "fun_facts_sync"
T_FACTS_REQUEST = "fun_facts_request"
T_NEW_FACTS = "new_facts"
T_TIME_REQUESTS = "time_requests"

ALL_TABLES = (T_CHILDREN, T_FACTS_SYNC, T_FACTS_REQUEST, T_NEW_FACTS, T_TIME_REQUESTS)

SINGLETON_ID = "1"

DEFAULT_COMMANDS = {
    "add_minutes": 0,
    "remove_minutes": 0,
    "set_daily_limit": -1,
    "weekly_limits": {},
    "device_locked": False,
}

# (typ, klucz, parametry). Typy: string(size) / integer / float / boolean.
# required=False + default, żeby częściowe zapisy (PATCH) i odczyty zawsze
# dawały sensowne wartości.
SCHEMA = {
    T_CHILDREN: [
        ("string",  "device_id",           {"size": 128, "required": True}),
        # child_id: to samo dla WSZYSTKICH urządzeń jednego dziecka. Wiersz
        # `children` to DZIECKO (wspólny limit/czas), a urządzenia są w polu
        # `devices`. Stare wiersze mają child_id="" - wtedy liczy się
        # device_id (każde urządzenie = osobne dziecko, jak dotychczas).
        ("string",  "child_id",            {"size": 128, "required": False, "default": ""}),
        ("string",  "devices",             {"size": 2000, "required": False, "default": "[]"}),    # JSON
        ("string",  "display_name",        {"size": 128, "required": False, "default": ""}),
        ("string",  "role",                {"size": 16,  "required": False, "default": "child"}),
        ("integer", "daily_limit_minutes", {"required": False, "default": 0}),
        ("string",  "weekly_limits",       {"size": 2000, "required": False, "default": "{}"}),     # JSON
        ("float",   "today_used_minutes",  {"required": False, "default": 0.0}),
        ("float",   "remaining_minutes",   {"required": False, "default": 0.0}),
        ("integer", "last_updated",        {"required": False, "default": 0}),
        ("string",  "commands",            {"size": 4000, "required": False, "default": None}),     # JSON
    ],
    T_FACTS_SYNC: [
        ("boolean", "enabled",         {"required": False, "default": True}),
        ("boolean", "default_enabled", {"required": False, "default": True}),
        ("string",  "facts",           {"size": 60000, "required": False, "default": "[]"}),        # JSON
        ("integer", "updated_at",      {"required": False, "default": 0}),
    ],
    T_FACTS_REQUEST: [
        ("boolean", "pending",     {"required": False, "default": False}),
        ("integer", "answered_at", {"required": False, "default": 0}),
    ],
    T_NEW_FACTS: [
        ("string",  "text",       {"size": 2000, "required": True}),
        ("string",  "action",     {"size": 16,   "required": False, "default": "add"}),
        ("string",  "child_id",   {"size": 128,  "required": False, "default": ""}),
        ("integer", "created_at", {"required": False, "default": 0}),
    ],
    T_TIME_REQUESTS: [
        ("string",  "device_id", {"size": 128, "required": True}),
        ("string",  "status",    {"size": 32,  "required": False, "default": "pending"}),
        ("integer", "timestamp", {"required": False, "default": 0}),
    ],
}

# Wiersze startowe (jedno-wierszowe tabele) - jak `insert ... on conflict do nothing`.
SEED_ROWS = {
    T_FACTS_SYNC: {"enabled": True, "default_enabled": True, "facts": "[]", "updated_at": 0},
    T_FACTS_REQUEST: {"pending": False, "answered_at": 0},
}


def row_id_for_device(device_id: str) -> str:
    """Deterministyczny $id wiersza dla danego device_id: 'd' + 35 znaków hex
    (limit $id w Appwrite to 36 znaków [A-Za-z0-9._-], bez znaku specjalnego
    na początku)."""
    return "d" + hashlib.sha1((device_id or "").encode("utf-8")).hexdigest()[:35]


def column_body(kind: str, key: str, params: dict) -> dict:
    """Ciało żądania POST .../columns/<kind> dla jednej kolumny."""
    body = {"key": key, "required": bool(params.get("required", False))}
    if kind == "string":
        body["size"] = int(params["size"])
    if not body["required"] and params.get("default") is not None:
        body["default"] = params["default"]
    return body
