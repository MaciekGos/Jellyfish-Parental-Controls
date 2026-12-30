"""ipc_backend.py - mostek Electron <-> Python dla panelu i konfiguratora.

Protokół: jedna linia JSON na żądanie i odpowiedź.
  Żądanie:  {"id": 1, "method": "panel.children", "params": {...}}
  Odpowiedź: {"id": 1, "result": <JSON>}
             {"id": 1, "error": "..."}

Uruchamiany na dwa sposoby:
  * dev:    python ipc_backend.py            (Electron/main.js w repo)
  * paczka: JellyfishPC.exe --ipc-backend    (main.py przekierowuje tutaj)

Dzięki temu zainstalowana aplikacja NIE potrzebuje systemowego Pythona -
Electron rozmawia z tym samym .exe, który jest już w folderze programu.
"""
import json
import os
import sys
import traceback

# Protokół musi iść osobnym strumieniem: moduły projektu (paths,
# appwrite_client, ...) potrafią pisać diagnostykę na stdout przy imporcie
# i przy wywołaniach. Podmieniamy stdout na /dev/null, a oryginał trzymamy
# do wysyłania odpowiedzi.
#
# UWAGA: PyInstaller z --windowed (bez konsoli) ustawia sys.stdin i
# sys.stdout na None. Wtedy `for line in sys.stdin` rzuca TypeError i cały
# backend cichnie, a Electron dostaje "Backend nie działa". Dlatego bierzemy
# DESKRYPTORY 0/1 bezpośrednio (rury przekazane przez Electron nadal istnieją)
# i tylko awaryjnie wracamy do sys.stdin/sys.stdout.
def _proto_stream(fd, mode):
    try:
        return os.fdopen(os.dup(fd), mode, encoding="utf-8",
                         errors="replace" if "r" in mode else None,
                         newline="\n")
    except Exception:
        return None


_PROTO_IN = _proto_stream(0, "r")
_PROTO_OUT = _proto_stream(1, "w")
if _PROTO_IN is None:
    _PROTO_IN = sys.stdin
if _PROTO_OUT is None:
    _PROTO_OUT = sys.stdout
try:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Leniwe importy - start ma być szybki, a część modułów (broker) może
# chwilowo nie odpowiadać.
_cache = {}


def _mod(name):
    if name not in _cache:
        __import__(name)
        _cache[name] = sys.modules[name]
    return _cache[name]


def _cfg():
    return _mod("config_manager").ConfigManager()


# PIN wpisany w Panelu Rodzica. Broker (SYSTEM) wymaga dowodu PIN-u przy
# zapisie ról i PIN-u, a dowód w broker_client wygasa po 10 minutach.
# Trzymamy go więc tutaj i odświeżamy przed każdą operacją, żeby zmiana roli
# nie została po cichu odrzucona (wcześniej panel pokazywał „OK”, a po
# ponownym otwarciu rola była stara).
_PANEL_PIN = ""
_AUTHED = False
_LOCK_THREADS = []


def _secure_mode():
    """Linux z zainstalowanym brokerem: mutacje wymagają odblokowanego
    panelu (poprawnego PIN-u w tym procesie)."""
    try:
        p = _mod("paths")
        return (not getattr(p, "IS_WINDOWS", True)) and bool(getattr(p, "USES_SHARED_CONFIG", False))
    except Exception:
        return False


def _onboarding_open():
    try:
        return not bool(_mod("shared_settings").is_onboarding_done())
    except Exception:
        return False


def _panel_pin_required():
    pin = (_PANEL_PIN or "").strip()
    if not pin:
        raise PermissionError("Wymagany PIN rodzica")
    return pin


def _refresh_pin_proof():
    # Dowód PIN-u w brokerze odświeżamy TYLKO dla odblokowanego panelu.
    # Nieudana próba verify_pin zeruje _AUTHED i _PANEL_PIN, więc błędny
    # PIN nie może po cichu odzyskać cudzego dowodu.
    if not _AUTHED or not _PANEL_PIN:
        return
    try:
        _mod("broker_client").remember_pin(_PANEL_PIN)
    except Exception:
        pass


def _forget_pin_proof():
    try:
        _mod("broker_client").forget_pin()
    except Exception:
        pass


def _is_dark():
    try:
        return bool(_mod("theme").is_dark_mode())
    except Exception:
        return False


def _num(value, default=0):
    try:
        return int(float(value))
    except Exception:
        return default


def _round_num(value, default=0):
    """Minuty pokazywane w panelu zaokraglamy do najblizszej calej
    (35 s = 0,58 min -> 1 min), zamiast obcinac do 0."""
    try:
        return int(round(float(value)))
    except Exception:
        return default


def _account():
    cfg = _cfg()
    acc = _mod("accounts_store").get_account(cfg.sid) or {}
    return cfg, acc


def _state_from_store():
    """Awaryjny stan konta bez ConfigManager - używany, gdy proces nie ma
    dostępu do chronionego folderu danych (np. uruchomiony bez elewacji).
    Panel nadal pokaże rolę i listę dzieci, zamiast pustego ekranu błędu."""
    sid, username = "", ""
    try:
        wa = _mod("windows_accounts")
        sid = wa.get_current_sid()
        username = wa.get_current_username()
    except Exception:
        pass
    acc = {}
    try:
        acc = _mod("accounts_store").get_account(sid) or {}
    except Exception:
        pass
    return {
        "sid": sid,
        "username": username,
        "role": acc.get("role", "child"),
        "lang": "pl",
        "display_name": acc.get("display_name") or username,
        "device_id": acc.get("device_id", ""),
        "child_id": acc.get("child_id", ""),
        "configured": True,
        "is_parent": acc.get("role") == "parent",
        "has_pin": True,
        "dark": _is_dark(),
        "remaining": 0,
        "limit": 0,
        "used": 0,
    }


# ----------------------------------------------------------------------
# Panel - dane
# ----------------------------------------------------------------------

def _remote_children():
    """{key: {"state": {...}, "commands": {...}, "devices": [...]}}"""
    aw = _mod("appwrite_client")
    try:
        if not aw.is_configured():
            return False, {}
        ok, data = aw.list_children()
        if not ok:
            return True, {}
        out = {}
        for key, dev in (data or {}).items():
            dev = dev or {}
            state = dev.get("state") or {}
            if state.get("role") == "parent":
                continue
            out[key] = dev
        return True, out
    except Exception:
        return False, {}


def _children_payload():
    accmod = _mod("accounts_store")
    local = {}
    for c in accmod.list_children() or []:
        did = (c.get("device_id") or "").strip()
        if did:
            local[did] = c

    configured, remote = _remote_children()
    items = []
    used_local = set()

    for key, dev in remote.items():
        state = dev.get("state") or {}
        commands = dev.get("commands") or {}
        devices = dev.get("devices") or state.get("devices") or []
        primary = (dev.get("device_id") or
                   (devices[0].get("device_id") if devices else "") or key)
        name = state.get("display_name") or dev.get("display_name") or primary or key

        loc = local.get(primary)
        if loc is None:
            for did, entry in local.items():
                if entry.get("child_id") == key:
                    loc = entry
                    primary = did
                    break
        if loc is not None:
            used_local.add(primary if primary in local else loc.get("device_id"))

        # Polecenia dodania/odebrania czasu, których dziecko jeszcze nie
        # zastosowało, doliczamy do wyświetlanego pozostałego czasu od razu
        # - inaczej panel po kliknięciu pokazywał starą wartość, dopóki
        # dziecko nie zgłosi nowego stanu (i wyglądało to na „cofanie się”).
        pend_add = max(0, int(_num(commands.get("add_minutes"), 0)))
        pend_rem = max(0, int(_num(commands.get("remove_minutes"), 0)))
        remaining = max(0, _round_num(state.get("remaining_minutes"))
                        + pend_add - pend_rem)
        items.append({
            "key": key,
            "device_id": primary,
            "child_id": state.get("child_id") or key,
            "name": name,
            "local": loc is not None,
            "sid": (loc or {}).get("sid", ""),
            "remaining": remaining,
            "limit": _round_num(state.get("daily_limit_minutes")),
            "weekly": state.get("weekly_limits") or {},
            "used": _round_num(state.get("today_used_minutes")),
            "locked": bool(commands.get("device_locked")),
            "devices": devices,
            "updated": state.get("last_updated", 0),
            "pending_add": pend_add,
            "pending_remove": pend_rem,
            "in_db": True,
        })

    for did, loc in local.items():
        if did in used_local:
            continue
        items.append({
            "key": did,
            "device_id": did,
            "child_id": loc.get("child_id", ""),
            "name": loc.get("display_name") or loc.get("username") or did,
            "local": True,
            "sid": loc.get("sid", ""),
            "remaining": 0,
            "limit": 0,
            "weekly": {},
            "used": 0,
            "locked": False,
            "devices": [],
            "in_db": False,
        })

    items.sort(key=lambda x: (x["name"] or "").lower())
    return {"configured": configured, "children": items}


def _strings_payload():
    """WSZYSTKIE napisy aplikacji w aktualnym języku.

    Wcześniej panel Electron dostawał tylko ręcznie wypisaną listę kluczy,
    więc każda nowa sekcja (Ciekawostki, Urządzenia, Licencje, kreator,
    ekran blokady) pokazywała surowe nazwy kluczy. Teraz bierzemy cały
    słownik lang.STRINGS, tak samo jak Tkinter.
    """
    L = _mod("lang")
    try:
        L.set_lang(_cfg().get_language() or "pl")
    except Exception:
        pass
    code = "pl"
    try:
        code = L.get_lang() or "pl"
    except Exception:
        pass
    out = {}
    for key, tr in getattr(L, "STRINGS", {}).items():
        try:
            out[key] = (tr or {}).get(code) or (tr or {}).get("pl") or key
        except Exception:
            out[key] = key
    try:
        version = _mod("version").APP_VERSION
    except Exception:
        version = ""
    label = out.get("version_label", "")
    out["version_label"] = label.replace("{v}", str(version)) if "{v}" in label else version
    try:
        out["languages"] = dict(L.LANGUAGES)
    except Exception:
        out["languages"] = {"pl": "Polski"}
    return out


def _licenses_payload():
    """Dane sekcji Licencje (te same co w Tkinterze)."""
    data = _mod("licenses_data")
    return {
        "dependencies": [
            {"name": n, "license": l, "url": u}
            for n, l, u in getattr(data, "LICENSE_DEPENDENCIES", ())
        ],
        "sound": dict(getattr(data, "MIXKIT_SOUND", {})),
    }


def _verify_pin(pin):
    global _PANEL_PIN, _AUTHED
    _AUTHED = False
    _PANEL_PIN = ""
    _forget_pin_proof()
    cfg = _cfg()
    pin = (pin or "").strip()
    if not cfg.has_pin():
        if not cfg.is_parent():
            return {"ok": False, "locked": 0, "error": "admin_pin_parent_only"}
        ok, _msg = cfg.validate_pin(pin)
        if not ok:
            return {"ok": False, "locked": 0, "error": "err_pin_digits"}
        cfg.set_pin(pin)
        _PANEL_PIN = pin
        _AUTHED = True
        _refresh_pin_proof()
        return {"ok": True, "locked": 0, "first": True}
    result_fn = getattr(cfg, "verify_pin_result", None)
    if result_fn is not None:
        ok, locked = result_fn(pin)
    else:
        ok, locked = cfg.verify_pin(pin), 0
    if ok:
        _PANEL_PIN = pin
        _AUTHED = True
        _refresh_pin_proof()
    else:
        _PANEL_PIN = ""
        _forget_pin_proof()
    return {"ok": bool(ok), "locked": int(locked or 0),
            "error": "" if ok else ("admin_pin_locked" if locked else "admin_wrong_pin")}


def _set_pin(pin):
    global _PANEL_PIN, _AUTHED
    cfg = _cfg()
    ok, _msg = cfg.validate_pin(pin or "")
    if not ok:
        raise ValueError("err_pin_digits")
    cfg.set_pin(pin)
    _PANEL_PIN = (pin or "").strip()
    # Ustawienie PIN-u (kreator albo zmiana z odblokowanego panelu czyści
    # - obie ścieżki są już autoryzowane przez gate()) odblokowuje panel
    # w tym procesie i odświeża dowód w brokerze.
    _AUTHED = True
    _refresh_pin_proof()
    return True


def _set_device_id(new_id):
    new_id = (new_id or "").strip()
    if not new_id:
        raise ValueError("err_device_empty")
    if " " in new_id:
        raise ValueError("err_device_space")
    cfg, acc = _account()
    sid = cfg.sid
    old = (acc.get("device_id") or "").strip()
    if new_id == old:
        return _state_payload()
    if _mod("accounts_store").device_id_taken(new_id, exclude_sid=sid):
        raise ValueError("err_device_taken_local")
    aw = _mod("appwrite_client")
    if old and aw.is_configured():
        try:
            if not aw.rename_child(old, new_id):
                raise ValueError("err_rename_failed")
        except ValueError:
            raise
        except Exception:
            raise ValueError("err_rename_failed")
    _mod("accounts_store").set_account(
        sid, acc.get("role", "child"), username=cfg.username,
        device_id=new_id, display_name=cfg.get_display_name())
    try:
        aw._config = None
    except Exception:
        pass
    return _state_payload()


def _state_payload():
    try:
        cfg, acc = _account()
    except Exception:
        return _state_from_store()
    try:
        configured = bool(_mod("appwrite_client").is_configured())
    except Exception:
        configured = False
    try:
        has_pin = bool(cfg.has_pin())
    except Exception:
        has_pin = False
    return {
        "sid": cfg.sid,
        "username": cfg.username,
        "role": cfg.get_role(),
        "lang": cfg.get_language() or "pl",
        "display_name": cfg.get_display_name() or cfg.username,
        "device_id": acc.get("device_id", ""),
        "child_id": acc.get("child_id", ""),
        "configured": configured,
        "is_parent": cfg.is_parent(),
        "has_pin": has_pin,
        "dark": _is_dark(),
        "remaining": _round_num(cfg.get_remaining_minutes()),
        "limit": _round_num(cfg.get_daily_limit_minutes()),
        "used": _round_num(cfg.get_used_minutes()),
        "weekly": cfg.get_weekly_limits() or {},
    }


# ----------------------------------------------------------------------
# Panel - akcje na dzieciach
# ----------------------------------------------------------------------

def _send(device_id, command):
    if not device_id:
        raise ValueError("Nie wybrano urządzenia")
    if not _mod("appwrite_client").send_command_to_device(device_id, command):
        raise RuntimeError("Nie udało się wysłać polecenia. Sprawdź połączenie z Appwrite i uprawnienia.")
    return True


def _delete_child(device_id):
    aw = _mod("appwrite_client")
    accmod = _mod("accounts_store")
    ok = bool(aw.delete_device(device_id)) if aw.is_configured() else True
    if not ok:
        raise RuntimeError("Nie udało się usunąć profilu z Appwrite")
    # Lokalne konta, które były tym dzieckiem, przestają nim być - inaczej
    # panel dalej pokazywałby kafelek usuniętego dziecka.
    try:
        for sid, entry in (accmod.all_accounts() or {}).items():
            if entry.get("role") == "child" and entry.get("device_id") == device_id:
                accmod.set_account(sid, "skipped", username=entry.get("username", ""),
                                   device_id="", child_id="")
    except Exception:
        pass
    try:
        aw._config = None
    except Exception:
        pass
    return ok


def _set_role(role, device_id=""):
    if role not in ("parent", "child", "skipped"):
        raise ValueError("Nieprawidłowa rola")
    cfg, old = _account()
    sid = cfg.sid
    username = cfg.username
    old_role = cfg.get_role()
    old_device = (old.get("device_id") or "").strip()

    if role == "child":
        device_id = (device_id or "").strip()
        if not device_id:
            raise ValueError("Podaj nazwę urządzenia dziecka")
        if " " in device_id:
            raise ValueError("Nazwa urządzenia nie może zawierać spacji")
        # Konto administratora może być dzieckiem - program tylko ostrzega.
        try:
            if _mod("accounts_store").device_id_taken(device_id, exclude_sid=sid):
                raise ValueError("Ta nazwa urządzenia jest już zajęta")
        except ValueError:
            raise
        except Exception:
            pass

    aw = _mod("appwrite_client")
    if old_role == "child" and role != "child" and old_device:
        try:
            aw.delete_device(old_device)
        except Exception:
            pass

    _mod("accounts_store").set_account(
        sid, role, username=username,
        device_id=(device_id if role == "child" else ""),
        display_name=cfg.get_display_name(),
        child_id=("" if role != "child" else None),
    )
    cfg.set_role(role)

    # Broker może ODRZUCIĆ zapis ról (wymaga dowodu PIN-u rodzica) - wtedy
    # wcześniej wyglądało to jak sukces, a po ponownym otwarciu panelu rola
    # była stara. Sprawdzamy, czy rola faktycznie się zapisała.
    try:
        saved_role = (_mod("accounts_store").get_account(sid) or {}).get("role")
    except Exception:
        saved_role = None
    if saved_role != role:
        try:
            import debug_log
            debug_log.log("ipc_backend:set_role_not_saved",
                          detail="sid=%r rola=%r zapisana=%r" % (sid, role, saved_role))
        except Exception:
            pass
        raise ValueError("err_role_save_failed")

    if role == "child" and device_id:
        try:
            aw._init_commands(device_id)
            aw.push_state(cfg)
        except Exception:
            pass

    try:
        aw._config = None
    except Exception:
        pass
    return _state_payload()


# ----------------------------------------------------------------------
# Dispatch
# ----------------------------------------------------------------------


# ----------------------------------------------------------------------
# Ciekawostki
# ----------------------------------------------------------------------

def _facts_payload():
    ff = _mod("fun_facts")
    settings = {}
    try:
        settings = ff.get_settings() or {}
    except Exception:
        settings = {}
    items = []
    try:
        for entry in ff.get_parent_facts() or []:
            items.append({"text": entry.get("text", ""),
                          "child_id": entry.get("child_id", "")})
    except Exception:
        items = []
    return {
        "enabled": bool(settings.get("enabled", True)),
        "default_enabled": bool(settings.get("default_enabled", True)),
        "items": items,
    }


def _facts_sync():
    try:
        _mod("appwrite_client").sync_fun_facts_now()
    except Exception:
        pass


# ----------------------------------------------------------------------
# Appwrite - połączenie (OAuth lub ręczne) uruchamiane z Electrona
# ----------------------------------------------------------------------

_oauth = {"stop": None, "status": "idle", "result": None, "error": None}


def _oauth_start(keep_password=False):
    mod = _mod("appwrite_wizard")
    _oauth.update({"status": "opening", "result": None, "error": None})

    def on_update(status):
        _oauth["status"] = status or "working"

    def on_done(res):
        try:
            mod.commit_config(res)
            _oauth["result"] = {"ok": True,
                                "project_url": res.get("project_url", ""),
                                "project_id": res.get("project_id", "")}
            _oauth["status"] = "done"
        except Exception as exc:
            _oauth["error"] = "commit: %s" % exc
            _oauth["status"] = "error"

    def on_error(msg):
        _oauth["error"] = str(msg)
        _oauth["status"] = "error"

    try:
        stop = mod.start_oauth_connect(on_update, on_done, on_error,
                                       keep_password=bool(keep_password))
    except Exception as exc:
        _oauth["error"] = str(exc)
        _oauth["status"] = "error"
        return {"ok": False, "error": str(exc)}
    _oauth["stop"] = stop
    return {"ok": True, "status": _oauth["status"]}


def _oauth_manual(url, project_id, email, password, keep_password=False):
    import threading

    def work():
        try:
            res = _mod("appwrite_client").provision_manual(
                url, project_id, email, password, bool(keep_password))
            _mod("appwrite_wizard").commit_config(res)
            _oauth["result"] = {"ok": True,
                                "project_url": res.get("project_url", ""),
                                "project_id": res.get("project_id", "")}
            _oauth["status"] = "done"
        except Exception as exc:
            _oauth["error"] = str(exc)
            _oauth["status"] = "error"

    _oauth.update({"status": "provisioning", "result": None, "error": None})
    threading.Thread(target=work, daemon=True, name="AwManualConnect").start()
    return {"ok": True}


def _devices_payload():
    cfg = {}
    try:
        cfg = _mod("appwrite_client")._load_config() or {}
    except Exception:
        cfg = {}
    status = {}
    try:
        status = _mod("appwrite_client").connection_status() or {}
    except Exception:
        status = {"state": "unknown"}
    return {
        "configured": bool(cfg.get("project_url") and cfg.get("project_id")),
        "project_url": cfg.get("project_url", ""),
        "project_id": cfg.get("project_id", ""),
        "state": status.get("state", "unknown"),
        "days_left": status.get("days_left"),
        "auto_renew": bool(status.get("auto_renew")),
    }


# ----------------------------------------------------------------------
# Kreator startowy (onboarding)
# ----------------------------------------------------------------------

def _onboarding_users():
    users = _mod("windows_accounts").list_local_users() or []
    accounts = _mod("accounts_store").all_accounts() or {}
    current = ""
    try:
        current = _mod("windows_accounts").get_current_sid()
    except Exception:
        pass
    out = []
    for u in users:
        sid = u.get("sid") or ""
        entry = accounts.get(sid) or {}
        out.append({
            "sid": sid,
            "username": u.get("username") or u.get("name") or "",
            "admin": bool(u.get("admin") or u.get("is_admin")),
            "role": entry.get("role", ""),
            "device_id": entry.get("device_id", ""),
            "display_name": entry.get("display_name", ""),
            "current": sid == current,
        })
    return out


def _onboarding_apply(assignments):
    """Zapisuje role kont z kreatora (bez skomplikowanego scalania z Tk)."""
    accmod = _mod("accounts_store")
    aw = _mod("appwrite_client")
    configured = False
    try:
        configured = bool(aw.is_configured())
    except Exception:
        configured = False
    users = {u.get("sid"): u for u in (_mod("windows_accounts").list_local_users() or [])}
    seen = set()
    for assignment in assignments or []:
        sid = (assignment.get("sid") or "").strip()
        role = assignment.get("role") or "skipped"
        user = users.get(sid)
        if not user or sid in seen or role not in ("parent", "child", "skipped"):
            raise ValueError("Nieprawidłowe przypisanie konta")
        seen.add(sid)
        if role == "child":
            # Konto administratora może być dzieckiem - tylko ostrzeżenie w GUI.
            did = (assignment.get("device_id") or "").strip()
            if not did or " " in did:
                raise ValueError("Podaj prawidłową nazwę urządzenia dziecka")
    saved = 0
    for a in assignments or []:
        sid = (a.get("sid") or "").strip()
        role = a.get("role") or "skipped"
        if role not in ("parent", "child", "skipped"):
            role = "skipped"
        username = (users[sid].get("username") or users[sid].get("name") or "").strip()
        device_id = (a.get("device_id") or "").strip() if role == "child" else ""
        if not sid:
            continue
        child_id = ""
        if role == "child" and device_id and configured:
            child_id = aw.create_child(username or device_id, device_id) or ""
            if not child_id:
                raise RuntimeError("Nie udało się utworzyć profilu dziecka w Appwrite")
        accmod.set_account(sid, role, username=username,
                           device_id=device_id,
                           display_name=username or device_id,
                           child_id=child_id or None)
        saved += 1
    try:
        cfg = _cfg()
        entry = (_mod("accounts_store").get_account(cfg.sid) or {})
        if entry.get("role"):
            cfg.set_role(entry["role"])
    except Exception:
        pass
    try:
        aw._config = None
    except Exception:
        pass
    has_child = False
    try:
        has_child = any(c.get("role") == "child"
                        for c in (_mod("accounts_store").all_accounts() or {}).values())
    except Exception:
        has_child = False
    has_pin = False
    try:
        has_pin = bool(_cfg().has_pin())
    except Exception:
        has_pin = False
    return {"ok": True, "saved": saved,
            "requires_pin": bool(has_child and not has_pin)}


def _rename_child(device_id, new_id, sid=""):
    device_id = (device_id or "").strip()
    new_id = (new_id or "").strip()
    if not device_id or not new_id:
        raise ValueError("err_device_empty")
    if " " in new_id:
        raise ValueError("err_device_space")
    if new_id == device_id:
        return _children_payload()
    accmod = _mod("accounts_store")
    if accmod.device_id_taken(new_id, exclude_sid=sid or None):
        raise ValueError("err_device_taken_local")
    aw = _mod("appwrite_client")
    if aw.is_configured():
        try:
            if not aw.rename_child(device_id, new_id):
                raise ValueError("err_rename_failed")
        except ValueError:
            raise
        except Exception:
            raise ValueError("err_rename_failed")
    try:
        for sid_key, entry in (accmod.all_accounts() or {}).items():
            if entry.get("role") == "child" and entry.get("device_id") == device_id:
                if sid and sid_key != sid:
                    continue
                accmod.set_account(sid_key, "child",
                                   username=entry.get("username", ""),
                                   device_id=new_id,
                                   display_name=entry.get("display_name") or new_id,
                                   child_id=entry.get("child_id") or None)
    except Exception:
        pass
    try:
        aw._config = None
    except Exception:
        pass
    return _children_payload()


_MUTATING_METHODS = frozenset({
    "account.set_role", "account.add_minutes", "account.remove_minutes",
    "account.set_weekly", "account.set_pin", "account.set_device_id",
    "account.set_display_name", "account.lock_now",
    "panel.add_minutes", "panel.remove_minutes", "panel.set_limit",
    "panel.set_weekly", "panel.lock", "panel.unlock", "panel.delete_child",
    "panel.create_child", "panel.merge_children", "panel.set_display_name",
    "panel.rename_child", "panel.set_popup_position",
    "onboarding.apply", "onboarding.set_pin", "onboarding.finish",
    "facts.set_enabled", "facts.set_default", "facts.add", "facts.remove",
    "appwrite.connect", "appwrite.connect_manual",
})


def dispatch(method, params):
    params = params or {}
    _refresh_pin_proof()

    if _secure_mode() and method in _MUTATING_METHODS and not _AUTHED:
        # Przed ukończeniem kreatora dozwolone są tylko kroki kreatora
        # (i połączenie z bazą). Po ukończeniu konfiguracji każda mutacja
        # wymaga poprawnego PIN-u w tym procesie (app.verify_pin).
        setup_ok = (method.startswith("onboarding.")
                    or method in ("appwrite.connect", "appwrite.connect_manual"))
        if not (setup_ok and _onboarding_open()):
            raise PermissionError("Wymagane odblokowanie panelu PIN-em")

    if method == "ping":
        return "pong"
    if method == "app.strings":
        return _strings_payload()
    if method == "app.verify_pin":
        return _verify_pin(params.get("pin", ""))

    # --- stan aplikacji / konta -------------------------------------
    if method == "app.state":
        return _state_payload()
    if method == "app.quit":
        return True
    if method == "account.set_role":
        return _set_role(params.get("role", ""), params.get("device_id", ""))
    if method == "account.set_language":
        cfg = _cfg()
        cfg.set_language(params.get("lang", "en"))
        _mod("lang").set_lang(cfg.get_language())
        return _state_payload()
    if method == "account.add_minutes":
        minutes = max(1, _num(params.get("minutes"), 30))
        if sys.platform.startswith("linux"):
            # Panel to osobny proces, a główny proces trzyma własny
            # ConfigManager i co sekundę zapisuje profil. Zapis z tego
            # procesu byłby nadpisany w ciągu sekundy, a timer w głównej
            # aplikacji dalej widziałby 0 min - odliczanie „Koniec czasu”
            # i blokada szłyby dalej mimo dodania czasu. Dlatego czas
            # dodajemy w GŁÓWNEJ aplikacji (control_ipc); ona przy okazji
            # anuluje odliczanie. Gdy główna aplikacja nie działa, zapis
            # idzie bezpośrednio do profilu (odczyta go przy następnym
            # starcie).
            import control_ipc
            try:
                control_ipc.request("add_minutes",
                                    {"minutes": minutes,
                                     "pin": _panel_pin_required()},
                                    timeout=3.0)
                return _state_payload()
            except Exception as exc:
                if os.path.exists(control_ipc.socket_path()):
                    raise RuntimeError(
                        "Nie udało się dodać czasu (czy główna aplikacja "
                        "JellyfishPC działa?): %s" % exc
                    )
        cfg = _cfg()
        cfg.add_extra_minutes(minutes)
        try:
            _mod("appwrite_client").push_state_now(cfg)
        except Exception:
            pass
        return _state_payload()
    if method == "account.remove_minutes":
        minutes = max(1, _num(params.get("minutes"), 30))
        if sys.platform.startswith("linux"):
            import control_ipc
            try:
                control_ipc.request("remove_minutes",
                                    {"minutes": minutes,
                                     "pin": _panel_pin_required()},
                                    timeout=3.0)
                return _state_payload()
            except Exception as exc:
                if os.path.exists(control_ipc.socket_path()):
                    raise RuntimeError(
                        "Nie udało się odjąć czasu (czy główna aplikacja "
                        "JellyfishPC działa?): %s" % exc
                    )
        cfg = _cfg()
        cfg.remove_minutes(minutes)
        try:
            _mod("appwrite_client").push_state_now(cfg)
        except Exception:
            pass
        return _state_payload()
    if method == "account.set_weekly":
        cfg = _cfg()
        limits = params.get("limits") or {}
        cfg.set_weekly_limits({str(k): max(0, _num(v)) for k, v in limits.items()})
        try:
            _mod("appwrite_client").push_state_now(cfg)
        except Exception:
            pass
        return _state_payload()
    if method == "account.set_pin":
        return _set_pin(params.get("pin", ""))
    if method == "account.set_device_id":
        return _set_device_id(params.get("device_id", ""))
    if method == "account.set_display_name":
        name = (params.get("name") or "").strip()
        if not name:
            raise ValueError("Nazwa nie może być pusta")
        cfg = _cfg()
        _mod("accounts_store").set_account(
            cfg.sid, cfg.get_role(), username=cfg.username,
            display_name=name)
        cfg.set_display_name(name)
        return _state_payload()

    # --- panel: pozycja popupow -------------------------------------
    if method == "panel.popup_position":
        return _mod("shared_settings").get_popup_position()
    if method == "panel.set_popup_position":
        ss = _mod("shared_settings")
        fx = params.get("fx")
        fy = params.get("fy")
        if fx is None or fy is None:
            return ss.reset_popup_position()
        return ss.set_popup_position(fx, fy)

    # --- panel: dzieci ----------------------------------------------
    if method == "panel.children":
        return _children_payload()
    if method == "panel.add_minutes":
        return _send(params.get("device_id", ""),
                     {"add_minutes": max(1, _num(params.get("minutes"), 15))})
    if method == "panel.remove_minutes":
        return _send(params.get("device_id", ""),
                     {"remove_minutes": max(1, _num(params.get("minutes"), 15))})
    if method == "panel.set_limit":
        return _send(params.get("device_id", ""),
                     {"set_daily_limit": max(0, _num(params.get("minutes"), 0))})
    if method == "panel.set_weekly":
        limits = params.get("limits") or {}
        clean = {}
        for day, value in limits.items():
            clean[str(day)] = max(0, _num(value, 0))
        return _send(params.get("device_id", ""), {"weekly_limits": clean})
    if method == "panel.lock":
        return _send(params.get("device_id", ""), {"device_locked": True})
    if method == "panel.unlock":
        return _send(params.get("device_id", ""), {"device_locked": False})
    if method == "panel.delete_child":
        return _delete_child(params.get("device_id", ""))
    if method == "panel.create_child":
        name = (params.get("name") or "").strip()
        if not name:
            raise ValueError("Podaj nazwę dziecka")
        return _mod("appwrite_client").create_child(name) or ""
    if method == "panel.merge_children":
        ids = params.get("child_ids") or []
        if len(ids) < 2:
            raise ValueError("Wybierz co najmniej dwoje dzieci")
        return _mod("appwrite_client").merge_children(
            ids, name=(params.get("name") or "").strip()) or ""
    if method == "panel.set_display_name":
        device_id = params.get("device_id", "")
        name = (params.get("name") or "").strip()
        if not name:
            raise ValueError("err_positive")
        ok = bool(_mod("appwrite_client").set_display_name(device_id, name))
        if not ok:
            raise RuntimeError("Nie udało się zapisać nazwy w Appwrite")
        try:
            for sid_key, entry in (_mod("accounts_store").all_accounts() or {}).items():
                if entry.get("role") == "child" and entry.get("device_id") == device_id:
                    _mod("accounts_store").set_account(
                        sid_key, "child", username=entry.get("username", ""),
                        device_id=device_id, display_name=name,
                        child_id=entry.get("child_id") or None)
        except Exception:
            pass
        return ok

    # --- konfigurator / konta Windows -------------------------------
    if method == "onboarding.users":
        users = _mod("windows_accounts").list_local_users()
        accounts = _mod("accounts_store").all_accounts()
        out = []
        for u in users or []:
            sid = u.get("sid") or ""
            entry = accounts.get(sid) or {}
            out.append({
                "sid": sid,
                "username": u.get("username") or u.get("name") or "",
                "admin": bool(u.get("admin")),
                "role": entry.get("role", ""),
                "device_id": entry.get("device_id", ""),
            })
        return out
    if method == "onboarding.all_accounts":
        return _mod("accounts_store").all_accounts()

    if method == "app.languages":
        return dict(_mod("lang").LANGUAGES)
    if method == "app.licenses":
        return _licenses_payload()
    if method == "app.open_url":
        import webbrowser
        url = (params.get("url") or "").strip()
        if not url:
            return False
        return bool(webbrowser.open_new_tab(url))
    if method == "app.open_path":
        import subprocess
        p = (params.get("path") or "").strip()
        if not p or not os.path.exists(p):
            return False
        try:
            os.startfile(p)  # type: ignore[attr-defined]
        except Exception:
            subprocess.Popen(["xdg-open", p])
        return True

    # --- ciekawostki --------------------------------------------------
    if method == "facts.state":
        return _facts_payload()
    if method == "facts.set_enabled":
        _mod("fun_facts").set_enabled(bool(params.get("value", True)))
        _facts_sync()
        return _facts_payload()
    if method == "facts.set_default":
        _mod("fun_facts").set_default_facts_enabled(bool(params.get("value", True)))
        _facts_sync()
        return _facts_payload()
    if method == "facts.add":
        text = (params.get("text") or "").strip()
        if not text:
            raise ValueError("err_positive")
        _mod("fun_facts").add_parent_fact(text, (params.get("child_id") or "").strip())
        _facts_sync()
        return _facts_payload()
    if method == "facts.remove":
        _mod("fun_facts").remove_parent_fact(
            (params.get("text") or ""), (params.get("child_id") or "").strip())
        _facts_sync()
        return _facts_payload()

    # --- Appwrite / urządzenia ---------------------------------------
    if method == "appwrite.is_configured":
        try:
            return bool(_mod("appwrite_client").is_configured())
        except Exception:
            return False
    if method == "devices.status":
        return _devices_payload()
    if method == "appwrite.connect":
        return _oauth_start(bool(params.get("keep_password")))
    if method == "appwrite.connect_manual":
        return _oauth_manual(params.get("project_url", ""),
                             params.get("project_id", ""),
                             params.get("email", ""),
                             params.get("password", ""),
                             bool(params.get("keep_password")))
    if method == "appwrite.connect_status":
        return {"status": _oauth.get("status"), "error": _oauth.get("error"),
                "result": _oauth.get("result")}
    if method == "appwrite.connect_cancel":
        stop = _oauth.get("stop")
        if isinstance(stop, dict):
            stop["stop"] = True
        _oauth["status"] = "cancelled"
        return True

    # --- kreator startowy --------------------------------------------
    if method == "onboarding.users":
        return _onboarding_users()
    if method == "onboarding.state":
        try:
            has_pin = bool(_cfg().has_pin())
        except Exception:
            has_pin = False
        try:
            lang_code = _cfg().get_language() or "pl"
        except Exception:
            lang_code = "pl"
        return {
            "users": _onboarding_users(),
            "configured": bool(_mod("appwrite_client").is_configured()),
            "has_pin": has_pin,
            "languages": dict(_mod("lang").LANGUAGES),
            "lang": lang_code,
            "children": _children_payload().get("children", []),
        }
    if method == "onboarding.apply":
        return _onboarding_apply(params.get("assignments") or [])
    if method == "onboarding.set_language":
        code = params.get("lang", "pl")
        cfg = _cfg()
        cfg.set_language(code)
        code = cfg.get_language() or code
        _mod("lang").set_lang(code)
        try:
            # Wspólne ustawienie dla całej maszyny - bez tego kreator
            # Tkintera (fallback) startowałby w innym języku niż wybrany
            # w Electronie.
            _mod("shared_settings").set_language(code)
        except Exception:
            pass
        return True
    if method == "onboarding.set_pin":
        return _set_pin(params.get("pin", ""))
    if method == "onboarding.finish":
        # Kreator Electrona jest jedynym kreatorem startowym od tej wersji -
        # bez tej flagi każdy kolejny start ponownie odpalał kreator
        # (wcześniej ustawiał ją wyłącznie kod Tkintera w startup.py).
        _mod("shared_settings").set_onboarding_done(True)
        return True

    if method == "panel.rename_child":
        return _rename_child(params.get("device_id", ""),
                             params.get("new_id", ""),
                             params.get("sid", ""))

    if method == "app.open_bundled_license":
        import subprocess as _sp
        p = os.path.join(_mod("paths").ASSETS_DIR, "fonts", "PHOSPHOR_LICENSE.txt")
        if not os.path.exists(p):
            return False
        try:
            os.startfile(p)  # type: ignore[attr-defined]
        except Exception:
            _sp.Popen(["xdg-open", p])
        return True

    if method == "account.lock_now":
        if sys.platform.startswith("linux"):
            # Panel to osobny proces Electrona, a ipc_backend jest jego
            # dzieckiem. Ekran blokady uruchomiony tutaj ginął razem z
            # zamknięciem panelu („tylko powiadomienie OK”) i trzymał grab
            # konkurujący z pauzą z głównego procesu. Przekazujemy więc
            # polecenie do głównej aplikacji (tray + timer + blokada + pauza
            # w jednym procesie). Nie zwracamy True, jeśli się nie udało.
            import control_ipc
            try:
                control_ipc.request("lock_now",
                                    {"pin": _panel_pin_required()},
                                    timeout=3.0)
            except Exception as exc:
                raise RuntimeError(
                    "Nie udało się pokazać ekranu blokady (czy główna "
                    "aplikacja JellyfishPC działa?): %s" % exc
                )
            return True
        from lock_overlay import show_lock_overlay
        _LOCK_THREADS[:] = [t for t in _LOCK_THREADS if t.is_alive()]
        _LOCK_THREADS.append(show_lock_overlay(_cfg()))
        return True

    raise ValueError("Nieznana metoda: %s" % method)


def main():
    out = _PROTO_OUT
    stream_in = _PROTO_IN
    if out is None or stream_in is None:
        # Brak podłączonego Electrona (np. uruchomienie z exploratora) -
        # nie ma z kim rozmawiać, kończymy bez wyjątku.
        return
    for line in stream_in:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            result = dispatch(req.get("method", ""), req.get("params"))
            resp = {"id": req_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            resp = {"id": req_id, "error": "%s: %s" % (type(exc).__name__, exc),
                    "trace": traceback.format_exc()}
        try:
            # ensure_ascii=True: konsola/pipe na Windows potrafi mieć cp1250
            # i wtedy zapis polskiego znaku rzucał UnicodeEncodeError,
            # cicho zrywając połączenie z panelem. JSON z \uXXXX jest
            # poprawnie parsowany przez JSON.parse w Electronie.
            out.write(json.dumps(resp, ensure_ascii=True) + "\n")
            out.flush()
        except Exception:
            traceback.print_exc(file=sys.stderr)
            continue

    # Po zamknięciu panelu blokada pozostaje aktywna do odblokowania.
    for thread in _LOCK_THREADS:
        thread.join()


if __name__ == "__main__":
    main()
