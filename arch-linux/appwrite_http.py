"""
appwrite_http.py - małe, samodzielne funkcje HTTP i logowania do Appwrite
(tylko biblioteka standardowa, bez zależności od reszty aplikacji), wspólne
dla appwrite_client.py (praca na co dzień) i appwrite_local_oauth.py
(kreator łączenia). Logika wyciągania sekretu sesji pochodzi 1:1 z
appwrite_probe_v5.py (kroki 5-6), który sprawdza ją na prawdziwym Appwrite Cloud.
"""

import gzip
import http.client
import json
import os
import threading
import time
import urllib.parse
from datetime import datetime, timezone

HTTP_TIMEOUT_S = 8
SESSION_FALLBACK_LIFETIME_S = 24 * 3600


def is_secure_endpoint(endpoint: str) -> bool:
    """Czy z tym adresem API wolno rozmawiać? Tylko https - sesja Appwrite
    (sekret) idzie w nagłówku, więc połączenie http oznaczałoby jej wyciek
    do sieci. Wyjątek: pętla zwrotna (lokalny Appwrite do testów)."""
    try:
        u = urllib.parse.urlsplit((endpoint or "").strip())
    except Exception:
        return False
    if u.scheme == "https":
        return True
    host = (u.hostname or "").lower()
    return u.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")


def origin_header() -> dict:
    """Opcjonalny nagłówek Origin (jak `--origin` w appwrite_probe_v5.py) -
    tylko gdy ustawiono JELLYFISHPC_APPWRITE_ORIGIN (np. http://localhost)."""
    origin = os.environ.get("JELLYFISHPC_APPWRITE_ORIGIN", "").strip()
    return {"Origin": origin} if origin else {}


# Jedno trwałe połączenie HTTPS na wątek i host (keep-alive). Każde nowe
# połączenie to kilka KB samego uzgadniania TLS - przy zapytaniach co kilka
# minut to więcej danych niż same zapytania. Połączenie zamknięte przez
# serwer po bezczynności jest po prostu otwierane na nowo (jedna próba).
_local = threading.local()
_shared = {"on": False, "pool": {}, "lock": threading.RLock()}


def use_shared_pool(on: bool = True):
    """Jedna pula połączeń dla WSZYSTKICH wątków procesu (zapytania są wtedy
    szeregowane blokadą). Dla brokera, który każde żądanie obsługuje w nowym
    wątku - pula „na wątek” nic by tam nie dawała."""
    _shared["on"] = bool(on)


def _connection(scheme: str, host: str, port, timeout: float, fresh: bool = False):
    if _shared["on"]:
        pool = _shared["pool"]
    else:
        pool = getattr(_local, "pool", None)
        if pool is None:
            pool = _local.pool = {}
    key = (scheme, host, port)
    conn = pool.get(key)
    if conn is not None and fresh:
        try:
            conn.close()
        except Exception:
            pass
        conn = None
    if conn is None:
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = pool[key] = cls(host, port, timeout=timeout)
    else:
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
    return conn, key


def _pool():
    return _shared["pool"] if _shared["on"] else getattr(_local, "pool", {})


def http_json(method: str, url: str, headers: dict = None, body=None, timeout: float = HTTP_TIMEOUT_S):
    if _shared["on"]:
        with _shared["lock"]:
            return _http_json(method, url, headers, body, timeout)
    return _http_json(method, url, headers, body, timeout)


def _http_json(method: str, url: str, headers: dict = None, body=None, timeout: float = HTTP_TIMEOUT_S):
    """-> (status, parsed_body, response_headers). Nigdy nie rzuca przy HTTP
    4xx/5xx; status 0 = błąd sieci (body to {"error": opis}). Nagłówki
    odpowiedzi mają klucze małymi literami, a `set-cookie-all` to lista."""
    hdrs = {"Accept": "application/json", "User-Agent": "JellyfishPC/1.0", "Accept-Encoding": "gzip"}
    hdrs.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    u = urllib.parse.urlsplit(url)
    target = (u.path or "/") + (("?" + u.query) if u.query else "")
    raw = status = msg = None
    last_err = None
    for attempt in (0, 1):
        conn, key = _connection(u.scheme, u.hostname, u.port, timeout, fresh=bool(attempt))
        try:
            conn.request(method, target, body=data, headers=hdrs)
            resp = conn.getresponse()
            rawb = resp.read()
            if (resp.getheader("Content-Encoding") or "").lower() == "gzip":
                rawb = gzip.decompress(rawb)          # mniej bajtów w sieci (JSON świetnie się kompresuje)
            raw = rawb.decode("utf-8", "replace")
            status, msg = resp.status, resp.msg
            if resp.will_close:
                conn.close()
                _pool().pop(key, None)
            break
        except Exception as e:      # sieć, DNS, SSL, timeout, połączenie zamknięte przez serwer
            last_err = e
            try:
                conn.close()
            except Exception:
                pass
            _pool().pop(key, None)
            # Ponawiamy RAZ tylko wtedy, gdy zepsuło się ponownie użyte połączenie
            # (serwer zamknął je po bezczynności) - nie przy timeoucie/DNS.
            if attempt == 0 and isinstance(e, (http.client.RemoteDisconnected, ConnectionResetError,
                                               BrokenPipeError, http.client.BadStatusLine,
                                               http.client.CannotSendRequest)):
                continue
            return 0, {"error": str(e)}, {}
    if status is None:
        return 0, {"error": str(last_err)}, {}
    rh = {k.lower(): v for k, v in msg.items()}
    rh["set-cookie-all"] = msg.get_all("Set-Cookie") or []
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        parsed = {"raw": raw[:300]}
    return status, parsed, rh


def extract_session_secret(body, rh: dict, pid: str):
    """Sekret sesji klienta: Appwrite zwraca w body pole `secret` PUSTE
    (wypełnia je tylko dla kluczy API). Prawdziwy sekret jest w nagłówku
    odpowiedzi X-Fallback-Cookies (JSON {"a_session_<projekt>": "..."}) oraz
    w ciasteczku Set-Cookie a_session_<projekt> - tak samo jak w
    appwrite_probe_v5.py. -> (secret, skąd)"""
    if isinstance(body, dict) and body.get("secret"):
        return body["secret"], "body"
    fb = rh.get("x-fallback-cookies")
    if fb:
        try:
            d = json.loads(fb)
            val = d.get(f"a_session_{pid}") or next(
                (v for k, v in d.items() if k.startswith("a_session_") and not k.endswith("_legacy")), None)
            if val:
                return val, "X-Fallback-Cookies"
        except ValueError:
            pass
    for want_legacy in (False, True):
        for c in rh.get("set-cookie-all", []):
            nm, _, rest = c.partition("=")
            if nm.startswith("a_session_") and nm.endswith("_legacy") == want_legacy:
                return rest.split(";", 1)[0], "Set-Cookie"
    return None, "brak"


def _parse_expire(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except Exception:
        return time.time() + SESSION_FALLBACK_LIFETIME_S


def login_ex(endpoint: str, project_id: str, email: str, password: str, timeout: float = 15):
    """Jak login(), ale zwraca też status HTTP: (ok, info|opis_błędu, status).
    status 0 / 429 / 5xx = awaria przejściowa (sieć, limit, serwer), a nie
    odrzucenie danych logowania - wołający nie powinien wtedy alarmować."""
    endpoint = (endpoint or "").rstrip("/")
    if not is_secure_endpoint(endpoint):
        return False, ("adres API musi uzywac https "
                       "(http dozwolone tylko dla 127.0.0.1/localhost)"), 0
    st, body, rh = http_json(
        "POST", f"{endpoint}/account/sessions/email",
        {"X-Appwrite-Project": project_id, **origin_header()},
        {"email": email, "password": password}, timeout=timeout)
    if st not in (200, 201):
        msg = body.get("message") if isinstance(body, dict) else ""
        return False, f"HTTP {st} {msg or body}", st
    secret, _via = extract_session_secret(body, rh, project_id)
    if not secret:
        return False, "serwer nie zwrócił sekretu sesji", st
    return True, {"secret": secret, "expires_at": _parse_expire(body.get("expire")),
                  "issued_at": time.time(), "user_id": body.get("userId", "")}, st


def login(endpoint: str, project_id: str, email: str, password: str, timeout: float = 15):
    """Logowanie e-mail/hasło użytkownika projektu. -> (True, {"secret",
    "expires_at", "issued_at", "user_id"}) albo (False, "opis błędu")."""
    ok, info, _st = login_ex(endpoint, project_id, email, password, timeout)
    return ok, info
