"""
accounts_store.py - centralna mapa: SID konta Windows -> rola.

Wypełniana przez kreator konfiguracji (onboarding.py), w którym rodzic
oznacza każde lokalne konto Windows jako "Rodzic" albo "Dziecko".
Konta oznaczone jako "Dziecko" NIE MOGĄ mieć uprawnień administratora -
ta reguła jest wymuszana w onboarding.py przed zapisem tutaj.

Ten plik jest też źródłem prawdy dla:
- Panelu Rodzica (lista wszystkich dzieci na komputerze),
- sprawdzania unikalności nazwy urządzenia dziecka (device_id) na tym
  komputerze, przy rejestrowaniu nowego dziecka.
"""

import threading

import paths
import broker_client

_lock = threading.Lock()


def _load() -> dict:
    # Patrz shared_settings.py / broker_client.py po pełne wyjaśnienie -
    # konto rodzica czyta plik bezpośrednio jak dotychczas, konto dziecka
    # (dla którego config\ jest teraz w pełni zablokowany) dostaje te
    # same dane za pośrednictwem broker_server.py (SYSTEM).
    return broker_client.safe_read_json(paths.ACCOUNTS_FILE, "accounts", {})


def _save(data: dict):
    broker_client.safe_write_json(paths.ACCOUNTS_FILE, "accounts", data)


def all_accounts() -> dict:
    """{sid: {"role": ..., "username": ..., "device_id": ..., "display_name": ...}}"""
    return _load()


def get_account(sid: str) -> dict | None:
    if not sid:
        return None
    return _load().get(sid)


def set_account(sid: str, role: str, username: str = "",
                device_id: str = None, display_name: str = None,
                child_id: str = None):
    # "skipped" = konto POMINIĘTE: ani rodzic, ani dziecko - program nie liczy
    # mu czasu, nie wysyła nic do bazy i nie pokazuje powiadomień.
    if role not in ("parent", "child", "skipped"):
        raise ValueError("role musi być 'parent', 'child' albo 'skipped'")
    with _lock:
        data = _load()
        entry = data.get(sid, {})
        entry["role"] = role
        entry["username"] = username or entry.get("username", "")
        if device_id is not None:
            entry["device_id"] = device_id
        entry.setdefault("device_id", "")
        if child_id is not None:
            # ID dziecka (grupy urządzeń) w Appwrite. Puste = to urządzenie
            # jest osobnym dzieckiem (zachowanie sprzed wprowadzenia grup).
            entry["child_id"] = child_id
        entry.setdefault("child_id", "")
        if display_name is not None:
            entry["display_name"] = display_name
        entry.setdefault("display_name", username or "")
        data[sid] = entry
        _save(data)


def remove_account(sid: str):
    with _lock:
        data = _load()
        data.pop(sid, None)
        _save(data)


def list_children() -> list:
    """Wszystkie konta dzieci skonfigurowane na tym komputerze."""
    out = []
    for sid, entry in _load().items():
        if entry.get("role") == "child":
            out.append({"sid": sid, **entry})
    return out


def list_parents() -> list:
    out = []
    for sid, entry in _load().items():
        if entry.get("role") == "parent":
            out.append({"sid": sid, **entry})
    return out


def device_id_taken(device_id: str, exclude_sid: str = None) -> bool:
    """Czy taka nazwa urządzenia (device_id) jest już zajęta przez inne
    dziecko skonfigurowane na tym komputerze?"""
    return bool(matching_device_id(device_id, exclude_sid))


def matching_device_id(device_id: str, exclude_sid: str = None) -> str:
    """Zwraca istniejącą nazwę urządzenia, zachowując jej oryginalną pisownię."""
    norm = (device_id or "").strip().lower()
    if not norm:
        return ""
    for sid, entry in _load().items():
        if sid == exclude_sid:
            continue
        existing = entry.get("device_id", "")
        if (entry.get("role") == "child" and
                existing.strip().lower() == norm):
            return existing
    return ""
