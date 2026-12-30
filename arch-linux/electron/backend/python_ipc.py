"""python_ipc.py - mostek Electron <-> Python.

Protokół: jedna linia JSON na żądanie i odpowiedź.
Żądanie:  {"id": 1, "method": "accounts.list_children", "params": {...}}
Odpowiedź: {"id": 1, "result": <dowolne JSON-serializowalne>}
           {"id": 1, "error": "..."}

Uruchamiany przez Electron (main.js) jako proces potomny. PYTHONPATH
musi wskazywać katalog główny projektu (rodzic katalogu electron/).
"""
import json
import os
import sys
import traceback

# Katalog główny projektu (rodzic katalogu electron/) musi być na ścieżce,
# żeby importować istniejące moduły (accounts_store, appwrite_client, ...).
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Leniwe importy - ładowanie przy pierwszym użyciu, żeby szybki start.


def _import(name):
    __import__(name)
    return sys.modules[name]


def dispatch(method, params):
    params = params or {}
    if method == "ping":
        return "pong"

    if method == "accounts.list_children":
        return _import("accounts_store").list_children()
    if method == "accounts.all_accounts":
        return _import("accounts_store").all_accounts()
    if method == "accounts.list_parents":
        return _import("accounts_store").list_parents()

    if method == "windows.list_local_users":
        return _import("windows_accounts").list_local_users()
    if method == "windows.current_sid":
        return _import("windows_accounts").get_current_sid()
    if method == "windows.current_username":
        return _import("windows_accounts").get_current_username()

    if method == "appwrite.is_configured":
        return _import("appwrite_client").is_configured()
    if method == "appwrite.list_children":
        ok, data = _import("appwrite_client").list_children()
        return {"ok": bool(ok), "children": data or {}}
    if method == "appwrite.delete_device":
        return bool(_import("appwrite_client").delete_device(params.get("device_id", "")))
    if method == "appwrite.create_child":
        return _import("appwrite_client").create_child(
            params.get("name", ""), params.get("device_id", "")
        )
    if method == "appwrite.attach_device_to_child":
        return bool(_import("appwrite_client").attach_device_to_child(
            params.get("child_id", ""), params.get("device_id", ""), params.get("name", "")
        ))

    raise ValueError(f"Nieznana metoda: {method}")


def main():
    # Moduły projektu (paths, accounts_store, ...) drukują informacje diagnostyczne
    # na stdout przy imporcie. Musimy je stłumić, żeby stdout zawierał wyłącznie
    # linie JSON protokołu IPC.
    _real_stdout = sys.stdout
    try:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        for _m in ("paths", "accounts_store", "windows_accounts", "appwrite_client"):
            try:
                __import__(_m)
            except Exception:
                pass
    finally:
        sys.stdout = _real_stdout

    # stdout w trybie tekstowym, bez buforowania.
    out = sys.stdout
    for line in sys.stdin:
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
            resp = {"id": req_id, "error": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc()}
        out.write(json.dumps(resp, ensure_ascii=False) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
