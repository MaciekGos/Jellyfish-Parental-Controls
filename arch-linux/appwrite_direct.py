"""
appwrite_direct.py - „bezpośrednia” rozmowa z Appwrite: tu leżą SEKRETY.

Ten moduł robi trzy rzeczy, których NIE wolno robić procesom na koncie
dziecka:
  1. czyta/zapisuje config\\firebase.json z zaszyfrowanym blobem sekretów
     (secret_store.py - Windows DPAPI, odszyfruje tylko SYSTEM),
  2. trzyma w pamięci sesję Appwrite (`session_secret`) i podpisuje nią
     zapytania (nagłówek X-Appwrite-Session),
  3. wykonuje same zapytania HTTP do API projektu.

W działającej aplikacji używa go WYŁĄCZNIE broker (broker_server.py, proces
SYSTEM). Procesy aplikacji (konto dziecka, rodzica) pracują w trybie
„broker” - patrz appwrite_client.py - i nigdy nie widzą sekretów: proszą
brokera o wykonanie konkretnej, sprawdzonej operacji (broker_core.py).
Tryb „direct” działa też w testach i na systemach bez brokera.

CO JEST SEKRETEM, A CO NIE
--------------------------
Sekret (tylko zaszyfrowany blob, odczyta go wyłącznie SYSTEM): sesja
(`session_secret` + terminy) i - TYLKO jeśli użytkownik świadomie zaznaczył
„automatyczne odnawianie” w kreatorze - e-mail i hasło użytkownika projektu.
DOMYŚLNIE HASŁA NIE MA: broker generuje je przy zakładaniu konta, loguje się
i od razu zapomina. Wtedy sesja (domyślnie do roku) jest odnawiana ręcznie,
jednym kliknięciem w kreatorze, a aplikacja przypomina o tym z wyprzedzeniem.
Appwrite NIE ma dla zwykłych sesji e-mailowych pary „długi + krótki token”
z refresh tokenem (updateSession służy tylko do odświeżania tokenów dostawców
OAuth), więc bezobsługowe odnawianie jest możliwe wyłącznie z zapamiętanym
hasłem - stąd wybór. Jawnie leżą tylko adres API, Project ID, ID bazy i ID
użytkownika projektu.

ODNAWIANIE: broker loguje się ponownie, gdy do końca sesji zostało mniej niż
RENEW_BEFORE_S (albo połowa jej długości, jeśli krótsza), po wygaśnięciu i po
błędzie 401 - z przerwami rosnącymi po porażkach (żeby nie wpaść w limit
logowań Appwrite). Jeśli się nie uda (hasło zmienione, użytkownik skasowany),
connection_status() zwraca „renewal_failed”, a aplikacja pokazuje komunikat.
"""

import os
import threading
import time

import paths
import broker_client
import secret_store
import appwrite_http as _http

CONFIG_PATH = paths.FIREBASE_FILE

DEFAULT_CONFIG = {
    "project_url": "",         # endpoint API, np. https://fra.cloud.appwrite.io/v1
    "project_id": "",
    "database_id": "",
    "account_user_id": "",     # ID użytkownika projektu (jawne; do odnowienia sesji bez hasła)
    "connected_via": "",       # "oauth" | "manual"
    "connected_at": 0,
    "session_secret": "",      # SEKRET - trafia tylko do zaszyfrowanego blobu
    "session_expires_at": 0,   # SEKRET (razem z sesją)
    "session_issued_at": 0,    # SEKRET (razem z sesją)
    "last_keepalive_at": 0,    # jawne: kiedy broker ostatnio wysłał codzienny sygnał życia
    "account_email": "",       # SEKRET - do automatycznego odnawiania sesji (tylko broker)
    "account_password": "",    # SEKRET - j.w.
}
SECRET_FIELDS = ("session_secret", "session_expires_at", "session_issued_at",
                 "account_email", "account_password")
DROPPED_FIELDS = ("project_ref", "anon_key", "access_token", "refresh_token", "expires_at")  # po Supabase
EXPIRING_SOON_DAYS = 30
RENEW_BEFORE_S = 30 * 86400
KEEPALIVE_EVERY_S = 20 * 3600
RENEW_BACKOFF_S = (60, 300, 1800, 10800)      # przerwy po kolejnych nieudanych próbach
HTTP_TIMEOUT_S = _http.HTTP_TIMEOUT_S

# Linux z brokerem (chroniony katalog /var/lib/jellyfishpc): proces aplikacji
# też nie widzi sekretów - sesję Appwrite trzyma rootowy broker. Tryb
# „direct” zostaje dla Windows-broker, brokera linuksowego (jawnie ustawia
# set_mode("direct")) oraz testów/deweloperki.
_MODE = "broker" if (os.name == "nt" or getattr(paths, "USES_SHARED_CONFIG", False)) else "direct"
_lock = threading.Lock()
_auth_failed = False       # ostatnie zapytanie dostało 401 -> sesja nieważna
_paused = False            # ostatnie zapytanie dostało 403 project_paused
_renew_lock = threading.Lock()
_renew = {"fails": 0, "transient": 0, "last": 0.0, "retry_at": 0.0, "error": ""}   # stan odnawiania
_last_ok_at = 0.0          # kiedy ostatnio jakiekolwiek zapytanie się udało (ruch sam utrzymuje projekt)


def set_mode(mode: str):
    """„direct” = ten proces ma prawo do sekretów (broker, testy);
    „broker” = proces aplikacji, który sekretów nie widzi."""
    global _MODE
    if mode not in ("direct", "broker"):
        raise ValueError(mode)
    _MODE = mode


def get_mode() -> str:
    return _MODE


def use_shared_connections():
    """Broker obsługuje każde żądanie w innym wątku - jedna wspólna pula
    połączeń (keep-alive), zamiast nowego uzgadniania TLS przy każdym zapytaniu."""
    _http.use_shared_pool(True)


# ---------------------------------------------------------------- config

def load_config() -> dict:
    """Zwraca config. W trybie „direct” - razem z odszyfrowanymi sekretami;
    w trybie „broker” - BEZ sekretów (tylko `has_credentials`)."""
    raw = broker_client.safe_read_json(CONFIG_PATH, "firebase", DEFAULT_CONFIG)
    blob = raw.pop("secrets_blob", "") or ""
    legacy = {k: raw.get(k) for k in SECRET_FIELDS if raw.get(k)}     # stary, jawny zapis
    for k in DROPPED_FIELDS:
        raw.pop(k, None)
    already = bool(raw.pop("has_credentials", False))                  # od brokera (konto dziecka)
    if _MODE == "direct":
        sec = {}
        if blob:
            try:
                sec = secret_store.unseal(blob)
            except secret_store.SecretStoreError as e:
                _log(f"nie można odszyfrować sekretów: {e}")
        merged = {**legacy, **sec}
        for k in SECRET_FIELDS:
            raw[k] = merged.get(k, DEFAULT_CONFIG[k])
    else:
        for k in SECRET_FIELDS:
            raw[k] = DEFAULT_CONFIG[k]
        raw["has_credentials"] = bool(already or blob or legacy.get("session_secret"))
    return raw


def save_config(cfg: dict) -> None:
    """Tylko tryb „direct” (broker): sekrety -> zaszyfrowany blob, reszta jawnie."""
    if _MODE != "direct":
        raise RuntimeError("save_config wolno wołać tylko w procesie z dostępem do sekretów")
    secrets = {k: cfg[k] for k in SECRET_FIELDS if cfg.get(k)}
    out = {k: v for k, v in cfg.items()
           if k not in SECRET_FIELDS and k not in DROPPED_FIELDS and k != "has_credentials"}
    out["secrets_blob"] = secret_store.seal(secrets) if secrets else ""
    broker_client.safe_write_json(CONFIG_PATH, "firebase", out)


def migrate_plaintext_secrets() -> bool:
    """Jednorazowo przy starcie brokera: jawne sekrety z dawnego pliku
    (albo hasło/e-mail z wcześniejszej wersji) -> zaszyfrowany blob, a
    jawny zapis znika z dysku. True, gdy coś zmieniono."""
    raw = broker_client.safe_read_json(CONFIG_PATH, "firebase", {})
    dirty = any(raw.get(k) for k in SECRET_FIELDS) or any(k in raw for k in DROPPED_FIELDS)
    if dirty:
        save_config(load_config())
        return True
    return False


def _log(msg):
    try:
        import debug_log
        debug_log.log("appwrite_direct", detail=msg)
    except Exception:
        pass


# ---------------------------------------------------------------- stan połączenia

def connection_status(cfg: dict = None) -> dict:
    """{"state": "not_configured"|"ok"|"expiring"|"renewal_failed"|"expired"|"paused",
        "days_left": int|None, "auto_renew": bool}.
    „expiring” = sesja kończy się, a nie mamy hasła do odnowienia;
    „renewal_failed” = hasło jest, ale ostatnie odnowienie się nie udało (trzeba
    połączyć ponownie w kreatorze)."""
    cfg = cfg or load_config()
    if not (cfg.get("project_url") and cfg.get("project_id")):
        return {"state": "not_configured", "days_left": None, "auto_renew": False}
    auto = bool(cfg.get("account_email") and cfg.get("account_password"))
    exp = int(cfg.get("session_expires_at") or 0)
    left = (exp - time.time()) / 86400 if exp else None
    days = None if left is None else max(0, int(left))
    if _paused:
        return {"state": "paused", "days_left": days, "auto_renew": auto}
    if auto and _renew["fails"] > 0 and (_auth_failed or left is None or left < EXPIRING_SOON_DAYS):
        return {"state": "renewal_failed", "days_left": days, "auto_renew": True}
    if auto and _renew["fails"] == 0 and (_auth_failed or (left is not None and left <= 0)):
        # Odnawiamy sami i nic nie wskazuje na złe dane logowania (np. chwilowo brak
        # internetu) - nie straszymy użytkownika, broker ponawia próby sam.
        return {"state": "ok", "days_left": 0, "auto_renew": True, "retrying": True}
    if _auth_failed or (left is not None and left <= 0):
        return {"state": "expired", "days_left": 0, "auto_renew": auto}
    if not auto and left is not None and left < EXPIRING_SOON_DAYS:
        return {"state": "expiring", "days_left": days, "auto_renew": False}
    return {"state": "ok", "days_left": days, "auto_renew": auto}


def session_valid(cfg: dict) -> bool:
    exp = int(cfg.get("session_expires_at") or 0)
    return bool(cfg.get("session_secret")) and (not exp or exp > time.time())


# ---------------------------------------------------------------- zapytania

def _renew_window(cfg: dict) -> float:
    exp, issued = int(cfg.get("session_expires_at") or 0), int(cfg.get("session_issued_at") or 0)
    return min(RENEW_BEFORE_S, (exp - issued) / 2) if (exp and issued and exp > issued) else RENEW_BEFORE_S


def maybe_renew(force: bool = False) -> dict:
    """Odnawia sesję logowaniem zapisanym e-mailem/hasłem, gdy trzeba (patrz
    docstring modułu). Wołać tylko w procesie z dostępem do sekretów. Zwraca
    aktualny config. Bezpieczne wywoływać często - robi coś tylko, gdy czas."""
    cfg = load_config()
    if _MODE != "direct" or not (cfg.get("account_email") and cfg.get("account_password")
                                 and cfg.get("project_url") and cfg.get("project_id")):
        return cfg
    now = time.time()
    exp = int(cfg.get("session_expires_at") or 0)
    due = force or not cfg.get("session_secret") or (exp and exp - now < _renew_window(cfg))
    if not due:
        return cfg
    with _renew_lock:
        cfg = load_config()                       # inny wątek mógł już odnowić
        exp = int(cfg.get("session_expires_at") or 0)
        if not force and cfg.get("session_secret") and exp and exp - now >= _renew_window(cfg):
            return cfg
        if now < _renew["retry_at"] or (force and now - _renew["last"] < 20):
            return cfg                                # przerwa po porażce / wymuszone nie częściej niż co 20 s
        _renew["last"] = now
        ok, info, status = _http.login_ex(cfg["project_url"], cfg["project_id"],
                                          cfg["account_email"], cfg["account_password"])
        if not ok:
            _renew["error"] = str(info)[:160]
            if status == 0 or status == 429 or status >= 500:
                # Awaria przejściowa (brak internetu, limit, serwer) - to NIE jest zły
                # login: nie alarmujemy, tylko próbujemy ponownie coraz rzadziej.
                _renew["transient"] += 1
                _renew["retry_at"] = now + min(900, 30 * 2 ** min(_renew["transient"] - 1, 5))
                return cfg
            _renew["fails"] += 1                      # dane logowania odrzucone
            _renew["retry_at"] = now + RENEW_BACKOFF_S[min(_renew["fails"], len(RENEW_BACKOFF_S)) - 1]
            _log(f"odnowienie sesji nieudane ({_renew['fails']}): {_renew['error']}")
            return cfg
        cfg.update(session_secret=info["secret"], session_expires_at=int(info["expires_at"]),
                   session_issued_at=int(info.get("issued_at") or now))
        save_config(cfg)
        global _auth_failed
        _auth_failed = False
        _renew.update(fails=0, transient=0, retry_at=0.0, error="")
        _log("sesja odnowiona automatycznie")
        return cfg


def call(cfg, method: str, path: str, data=None, params=None, timeout: float = None):
    """Zapytanie do API projektu sesją z `cfg` (cfg=None -> config z dysku, z
    automatycznym odnawianiem sesji; cfg=dict -> dokładnie ta sesja, bez
    odnawiania, np. migracja do drugiej bazy). -> (status, body)."""
    global _auth_failed, _paused, _last_ok_at
    explicit = cfg is not None
    cfg = cfg if explicit else maybe_renew()
    base = (cfg.get("project_url") or "").rstrip("/")
    if not base or not cfg.get("project_id"):
        return 0, {"error": "not configured"}
    if not _http.is_secure_endpoint(base):
        return 0, {"error": "insecure endpoint (wymagane https)"}
    if not session_valid(cfg):
        _auth_failed = True
        return 401, {"message": "session expired", "type": "session_expired"}
    for attempt in (0, 1):
        url = base + path
        if params:
            import urllib.parse
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        headers = {"X-Appwrite-Project": cfg["project_id"], "X-Appwrite-Session": cfg["session_secret"],
                   **_http.origin_header()}
        st, resp, _ = _http.http_json(method, url, headers, data, timeout or HTTP_TIMEOUT_S)
        if st == 401 and attempt == 0 and not explicit:
            fresh = maybe_renew(force=True)          # sesja unieważniona -> jedna próba odnowienia
            if fresh.get("session_secret") and fresh["session_secret"] != cfg.get("session_secret"):
                cfg = fresh
                continue
        break
    if st == 401:
        _auth_failed = True
    elif 200 <= st < 300:
        _auth_failed = False
        _paused = False
        _last_ok_at = time.time()
    elif st == 403 and isinstance(resp, dict) and (
            resp.get("type") == "project_paused" or "paused" in str(resp.get("message", "")).lower()):
        _paused = True
    if st == 0 or st >= 400:
        if st != 404:
            print(f"[Appwrite] HTTP {st} {method} {path}: {str(resp)[:200]}")
    return st, resp


def keepalive(force: bool = False) -> bool:
    """Codzienny, malutki sygnał życia, żeby darmowy projekt nie został wstrzymany
    z powodu nieaktywności (gdy komputer jest włączony, ale nic się nie dzieje).
    Pomijany, gdy w ostatnich KEEPALIVE_EVERY_S i tak był jakiś udany ruch;
    data ostatniego wysłania jest zapisana, więc restart niczego nie powtarza."""
    cfg = load_config()
    if _MODE != "direct" or not cfg.get("database_id") or not session_valid(cfg):
        return False
    now = time.time()
    if not force and (now - int(cfg.get("last_keepalive_at") or 0) < KEEPALIVE_EVERY_S
                      or now - _last_ok_at < KEEPALIVE_EVERY_S):
        return False
    st, _ = call(None, "GET", f"/tablesdb/{cfg['database_id']}/tables/fun_facts_request/rows/1")
    if 200 <= st < 300 or st == 404:
        cfg = load_config()
        cfg["last_keepalive_at"] = int(now)
        save_config(cfg)
        return True
    return False


def reset_renewal_state():
    """Po zatwierdzeniu nowego połączenia: zapominamy dawne porażki odnawiania."""
    global _auth_failed, _paused
    _renew.update(fails=0, transient=0, last=0.0, retry_at=0.0, error="")
    _auth_failed = False
    _paused = False


# ---------------------------------------------------------------- zakładanie konta (broker)

def _random_password() -> str:
    import base64
    import secrets
    return "Jf" + base64.urlsafe_b64encode(secrets.token_bytes(24)).rstrip(b"=").decode() + "!9"


def _bearer_call(endpoint, project_id, token, method, path, body=None):
    if not _http.is_secure_endpoint(endpoint):
        return 0, {"error": "insecure endpoint (wymagane https)"}, {}
    return _http.http_json(method, endpoint.rstrip("/") + path,
                           {"X-Appwrite-Project": project_id, "Authorization": f"Bearer {token}",
                            **_http.origin_header()}, body, 30)


def provision_account(endpoint: str, project_id: str, oauth_token: str, hint_user_id: str = "",
                      keep_password: bool = False) -> dict:
    """Wołane przez BROKERA po kreatorze OAuth: zakłada użytkownika projektu z
    losowym hasłem (albo, gdy podano istniejącego, ustawia mu nowe losowe hasło -
    nie przekraczamy wtedy limitu użytkowników), loguje go i zwraca komplet
    sekretów. Hasło nie opuszcza brokera. Wywołania Users API używają tokenu
    OAuth kreatora; ich kształt pochodzi z dokumentacji Appwrite i nie jest
    sprawdzony w appwrite_probe_v5.py. Rzuca RuntimeError przy niepowodzeniu."""
    import uuid
    password = _random_password()
    user_id = email = None
    if hint_user_id:
        st, d, _ = _bearer_call(endpoint, project_id, oauth_token, "GET", f"/users/{hint_user_id}")
        if st == 200 and isinstance(d, dict) and d.get("email"):
            st2, _d2, _ = _bearer_call(endpoint, project_id, oauth_token, "PATCH",
                                       f"/users/{hint_user_id}/password", {"password": password})
            if 200 <= st2 < 300:
                user_id, email = hint_user_id, d["email"]
    if not user_id:
        email = f"account+{uuid.uuid4().hex[:12]}@example.com"
        st, d, _ = _bearer_call(endpoint, project_id, oauth_token, "POST", "/users", {
            "userId": "unique()", "email": email, "password": password, "name": "Jellyfish"})
        if not (200 <= st < 300) or not isinstance(d, dict):
            raise RuntimeError(f"setup account creation failed: HTTP {st} {str(d)[:120]}")
        user_id = d.get("$id") or ""
    ok, info = _http.login(endpoint, project_id, email, password)
    if not ok:
        raise RuntimeError(f"account sign-in failed: {info}")
    out = {"account_user_id": user_id,
           "session_secret": info["secret"], "session_expires_at": int(info["expires_at"]),
           "session_issued_at": int(info.get("issued_at") or time.time())}
    if keep_password:                     # świadomy wybór użytkownika (automatyczne odnawianie)
        out.update(account_email=email, account_password=password)
    return out


def provision_manual(endpoint: str, project_id: str, email: str, password: str,
                     keep_password: bool = False) -> dict:
    """Tryb ręczny: istniejący użytkownik projektu, dane wpisane przez rodzica."""
    ok, info = _http.login(endpoint, project_id, email, password)
    if not ok:
        raise RuntimeError(f"sign-in failed: {info}")
    out = {"account_user_id": info.get("user_id", ""),
           "session_secret": info["secret"], "session_expires_at": int(info["expires_at"]),
           "session_issued_at": int(info.get("issued_at") or time.time())}
    if keep_password:
        out.update(account_email=email, account_password=password)
    return out
