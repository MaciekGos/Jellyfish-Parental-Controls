"""
shared_settings.py - ustawienia WSPÓLNE dla całego komputera (a nie
dla pojedynczego konta Windows): PIN rodzica, język interfejsu oraz flaga
informująca, czy kreator pierwszej konfiguracji został już przeprowadzony.

Dzięki wydzieleniu tego do osobnego pliku, PIN i język są takie same
niezależnie od tego, które konto (rodzica czy dziecka) w danej chwili
uruchamia aplikację - a osobne, per-konto dane (limit czasu, zużyty czas)
trzymane są gdzie indziej (patrz config_manager.py + paths.profile_file_for_sid).
"""

import hashlib
import math
import pin_hash
import threading
import time

import paths
import broker_client

_lock = threading.Lock()

DEFAULTS = {
    "pin_hash": "",
    "language": "en",
    "onboarding_done": False,
    # "Ciekawostki" pokazywane dziecku na ekranie blokady zamiast samego
    # zakazu - patrz fun_facts.py. Wspólne dla całego komputera (rodzic
    # konfiguruje raz, dotyczy wszystkich profili dzieci na tym PC).
    "fun_facts_enabled": False,
    "fun_facts_default_enabled": True,
    "fun_facts_parent": [],
    # Timestamp (int, sekundy unix) ostatniej ZMIANY powyższych trzech pól
    # - używany do rozstrzygania konfliktów przy synchronizacji z telefonem
    # przez Appwrite (patrz appwrite_client._sync_fun_facts): kto ma
    # NOWSZY timestamp, ten wygrywa i jego wersja jest zapisywana u
    # drugiej strony. 0 = nigdy jeszcze nie zmieniane lokalnie.
    "fun_facts_updated_at": 0,
    # Domyslna pozycja wszystkich popupow na ekranie (srodek okienka jako
    # ulamek szerokosci/wysokosci ekranu). Ustawiana w Panelu Rodzica.
    "popup_position": {"fx": 0.5, "fy": 0.9},
}

POPUP_POSITION_DEFAULT = {"fx": 0.5, "fy": 0.9}


def _load() -> dict:
    # Gdy wspólne dane są chronione (Linux), ZAWSZE pytamy brokera - nawet
    # konto administratora nie dostaje wtedy hasha PIN-u. Dzięki temu
    # blokada po błędnych próbach jest trwała i wspólna, a nie lokalna.
    if getattr(paths, "USES_SHARED_CONFIG", False):
        try:
            return {**DEFAULTS, **broker_client.broker_read("global_settings")}
        except Exception:
            return dict(DEFAULTS)
    # Windows: konto rodzica/administratora czyta plik bezpośrednio, konto
    # dziecka (config\ zablokowany przez ACL) dostaje dane od brokera SYSTEM.
    return broker_client.safe_read_json(
        paths.GLOBAL_SETTINGS_FILE, "global_settings", DEFAULTS)


def _save(data: dict):
    if getattr(paths, "USES_SHARED_CONFIG", False):
        broker_client.broker_write("global_settings", data)
        return
    broker_client.safe_write_json(paths.GLOBAL_SETTINGS_FILE, "global_settings", data)


def get_language() -> str:
    return _load().get("language", "en")


def set_language(code: str):
    with _lock:
        d = _load()
        d["language"] = code
        _save(d)


# ---- pozycja popupow ----------------------------------------------------

def _popup_fraction(value, fallback: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    if not math.isfinite(value):
        return float(fallback)
    return max(0.0, min(1.0, value))


def normalize_popup_position(raw) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    return {
        "fx": _popup_fraction(raw.get("fx"), POPUP_POSITION_DEFAULT["fx"]),
        "fy": _popup_fraction(raw.get("fy"), POPUP_POSITION_DEFAULT["fy"]),
    }


def get_popup_position() -> dict:
    try:
        d = _load()
    except Exception:
        d = {}
    return normalize_popup_position(d.get("popup_position"))


def set_popup_position(fx, fy) -> dict:
    pos = normalize_popup_position({"fx": fx, "fy": fy})
    with _lock:
        d = _load()
        d["popup_position"] = pos
        _save(d)
    return dict(pos)


def reset_popup_position() -> dict:
    return set_popup_position(POPUP_POSITION_DEFAULT["fx"],
                              POPUP_POSITION_DEFAULT["fy"])


def is_onboarding_done() -> bool:
    return bool(_load().get("onboarding_done", False))


def set_onboarding_done(value: bool = True):
    with _lock:
        d = _load()
        d["onboarding_done"] = value
        _save(d)


def has_pin() -> bool:
    d = _load()
    return bool(d.get("pin_hash") or d.get("pin_set"))


# Lokalna blokada PIN-u dla konta z bezpośrednim dostępem do pliku
# (rodzic/administrator). Konto dziecka ma własną, trwałą blokadę w brokerze
# (broker_core.check_pin); tutaj chodzi o to, żeby także panel rodzica nie
# pozwalał zgadywać 4-cyfrowego PIN-u bez ograniczeń.
PIN_MAX_FAILS = 5
PIN_LOCK_BASE_S = 30
PIN_LOCK_MAX_S = 300


def _int_or_zero(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def verify_pin_result(pin: str) -> tuple:
    """Sprawdza PIN i zwraca (ok, locked_for_seconds).

    Brak ustawionego PIN-u NIE jest już traktowany jako poprawny: puste lub
    nieustawione poświadczenie nie może odblokować ekranu blokady ani panelu
    rodzica. Zwracany `locked_for` pozwala UI pokazać czas blokady zamiast
    bez końca powtarzać „zły PIN”."""
    pin = str(pin or "").strip()
    if not pin:
        return False, 0

    d = _load()
    if d.get("pin_hash"):
        # Konto z bezpośrednim dostępem do pliku (administrator) porównuje lokalnie.
        now = time.time()
        try:
            lock_until = float(d.get("pin_lock_until", 0) or 0)
        except (TypeError, ValueError):
            lock_until = 0.0
        if lock_until > now:
            return False, max(1, int(lock_until - now + 0.999))

        ok = pin_hash.verify(pin, d["pin_hash"])
        if ok:
            if d.get("pin_failed_attempts") or d.get("pin_lock_until"):
                with _lock:
                    d2 = _load()
                    d2["pin_failed_attempts"] = 0
                    d2["pin_lock_until"] = 0
                    d2["pin_lock_count"] = 0
                    _save(d2)
            broker_client.remember_pin(pin)
            return True, 0

        with _lock:
            d2 = _load()
            fails = _int_or_zero(d2.get("pin_failed_attempts")) + 1
            d2["pin_failed_attempts"] = fails
            locked_for = 0
            if fails >= PIN_MAX_FAILS:
                locks = _int_or_zero(d2.get("pin_lock_count")) + 1
                delay = PIN_LOCK_BASE_S * (2 ** min(8, locks - 1))
                locked_for = min(PIN_LOCK_MAX_S, delay)
                d2["pin_lock_count"] = locks
                d2["pin_lock_until"] = now + locked_for
                d2["pin_failed_attempts"] = 0
            _save(d2)
        return False, locked_for

    if d.get("pin_set"):
        # Konto dziecka: hasha PIN-u nie dostaje - PIN sprawdza broker (z blokadą
        # po kolejnych błędach).
        try:
            ok, locked = broker_client.verify_pin(pin)
        except Exception:
            return False, 0
        if ok:
            broker_client.remember_pin(pin)  # dowód dla późniejszych zapisów (tylko w pamięci)
        return bool(ok), max(0, _int_or_zero(locked))

    # Brak PIN-u: fail-closed. Wcześniej zwracało True, więc dowolny tekst
    # (także pusty) przechodził weryfikację.
    return False, 0


def verify_pin(pin: str) -> bool:
    ok, _locked = verify_pin_result(pin)
    return ok


def set_pin(pin: str):
    d = _load()
    if (d.get("pin_set") and not d.get("pin_hash")) or (
            getattr(paths, "USES_SHARED_CONFIG", False) and not d.get("pin_hash")):
        # Konto bez dostępu do pliku: PIN ustawia broker (pierwszy PIN tylko
        # przed utworzeniem konta dziecka, później wymagany jest stary PIN
        # albo konto administratora).
        broker_client.set_pin(pin)
        return
    with _lock:
        d = _load()
        d["pin_hash"] = pin_hash.make(pin)
        _save(d)
    broker_client.remember_pin(pin)


# ---- Ciekawostki (fun facts) -------------------------------------------
# Przechowywane tutaj (a nie w config_manager.py per-profil), bo dotyczą
# całego komputera naraz - rodzic konfiguruje raz w Panelu Rodzica →
# Ciekawostki, a widoczne są na ekranie blokady KAŻDEGO dziecka na tym PC.

def _normalize_fact_entry(entry) -> dict:
    """Ujednolica wpis ciekawostki do postaci {"text":.., "child_id":..}.
    child_id == "" (albo brak) oznacza ciekawostkę GLOBALNĄ (widoczną dla
    wszystkich dzieci). Obsługuje też stary format (zwykły string) dla
    kompatybilności wstecznej z danymi zapisanymi przed dodaniem
    przypisywania ciekawostek per dziecko."""
    if isinstance(entry, str):
        return {"text": entry, "child_id": ""}
    if isinstance(entry, dict):
        return {"text": str(entry.get("text", "")), "child_id": entry.get("child_id") or ""}
    return {"text": "", "child_id": ""}


def get_fun_facts_settings() -> dict:
    d = _load()
    raw = d.get("fun_facts_parent", [])
    facts = [_normalize_fact_entry(e) for e in raw]
    facts = [f for f in facts if f["text"].strip()]
    return {
        "enabled": bool(d.get("fun_facts_enabled", False)),
        "default_enabled": bool(d.get("fun_facts_default_enabled", True)),
        # Lista słowników {"text": str, "child_id": str} - "" = globalna.
        "parent_facts": facts,
        "updated_at": int(d.get("fun_facts_updated_at", 0) or 0),
    }


def set_fun_facts_enabled(value: bool):
    with _lock:
        d = _load()
        d["fun_facts_enabled"] = bool(value)
        d["fun_facts_updated_at"] = int(time.time())
        _save(d)


def set_fun_facts_default_enabled(value: bool):
    with _lock:
        d = _load()
        d["fun_facts_default_enabled"] = bool(value)
        d["fun_facts_updated_at"] = int(time.time())
        _save(d)


def add_parent_fun_fact(text: str, child_id: str = ""):
    """Dodaje ciekawostkę. child_id="" (domyślnie) -> ciekawostka GLOBALNA,
    widoczna na ekranie blokady każdego dziecka. Podanie konkretnego
    child_id (device_id dziecka) przypisuje ją WYŁĄCZNIE temu dziecku."""
    text = (text or "").strip()
    child_id = (child_id or "").strip()
    if not text:
        return
    with _lock:
        d = _load()
        facts = [_normalize_fact_entry(e) for e in d.get("fun_facts_parent", [])]
        if not any(f["text"] == text and f["child_id"] == child_id for f in facts):
            facts.append({"text": text, "child_id": child_id})
        d["fun_facts_parent"] = facts
        d["fun_facts_updated_at"] = int(time.time())
        _save(d)


def remove_parent_fun_fact(text: str, child_id: str = ""):
    with _lock:
        d = _load()
        facts = [_normalize_fact_entry(e) for e in d.get("fun_facts_parent", [])]
        facts = [f for f in facts if not (f["text"] == text and f["child_id"] == (child_id or ""))]
        d["fun_facts_parent"] = facts
        d["fun_facts_updated_at"] = int(time.time())
        _save(d)


def replace_all_fun_facts(enabled: bool, default_enabled: bool, facts: list, updated_at: int):
    """Nadpisuje CAŁOŚĆ ustawień ciekawostek naraz - używane WYŁĄCZNIE przez
    appwrite_client._sync_fun_facts, gdy wersja z telefonu (Appwrite) jest
    nowsza niż nasza lokalna (patrz fun_facts_updated_at).

    CELOWO zapisujemy TU PRZEKAZANY `updated_at` (czas zmiany PO STRONIE
    TELEFONU), a NIE bieżący czas lokalny - inaczej przy następnym
    porównaniu nasza kopia wyglądałaby na "nowszą niż Appwrite" tylko
    dlatego, że właśnie ją zapisaliśmy, i lokalna zmiana rodzica sprzed
    chwili (starsza niż ta z telefonu, ale już zastosowana) mogłaby zostać
    błędnie odesłana z powrotem jako "wygrywająca"."""
    normalized = [_normalize_fact_entry(e) for e in (facts or [])]
    normalized = [f for f in normalized if f["text"].strip()]
    with _lock:
        d = _load()
        d["fun_facts_enabled"] = bool(enabled)
        d["fun_facts_default_enabled"] = bool(default_enabled)
        d["fun_facts_parent"] = normalized
        d["fun_facts_updated_at"] = int(updated_at or 0)
        _save(d)
