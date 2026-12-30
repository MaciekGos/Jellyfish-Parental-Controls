"""
appwrite_local_oauth.py - „Połącz z Appwrite” BEZ własnego serwera.

Zastępuje dawny supabase_local_oauth.py i działa dokładnie tak, jak sprawdza to
skrypt appwrite_probe_v5.py (kroki 1-8): Authorization Code + PKCE (S256),
klient PUBLICZNY (bez client_secret), adres powrotu na localhost.

JAK TO DZIAŁA
-------------
1. Aplikacja losuje `state` i klucz PKCE (`code_verifier`, S256) i
   uruchamia na chwilę mały odbiornik HTTP wyłącznie na 127.0.0.1.
2. Otwiera w domyślnej przeglądarce użytkownika stronę zgody Appwrite
   (/v1/oauth2/console/authorize) z adresem powrotu
   http://127.0.0.1:PORT/callback i zakresami (scope) opisanymi niżej.
3. Po zalogowaniu Appwrite odsyła przeglądarkę na ten adres z jednorazowym
   kodem. Odbiornik sprawdza `state` i odbiera kod.
4. Aplikacja wymienia kod na token (/v1/oauth2/console/token) SAMYM PKCE.
5. Wybiera projekt: istniejący „Jellyfish Parental Controls Database” z
   grantu albo tworzy nowy (organizacja: jedna = automatycznie, kilka =
   strona wyboru na tym samym lokalnym odbiorniku). Gdy tokenem nie da się
   utworzyć projektu, używa projektu wybranego na ekranie zgody.
6. Tym samym tokenem zakłada bazę + tabele + kolumny (TablesDB) i wiersze
   startowe, a konto użytkownika projektu zleca BROKEROWI (token OAuth idzie
   do niego, broker generuje hasło, loguje się i szyfruje sesję DPAPI; hasło
   zostaje zapamiętane TYLKO na życzenie - `keep_password`).
   Aplikacja dostaje tylko uchwyt, który zatwierdza commit_config(). Token OAuth żyje WYŁĄCZNIE w pamięci tego wątku
   i znika po zakończeniu - nie trafia na dysk ani do logów.

PRZYGOTOWANIE W KONSOLI APPWRITE (raz, dla dewelopera)
-------------------------------------------------------
Organizacja -> „Marketplace” -> „Add app”: typ = Public, Redirect URI =
http://127.0.0.1:53682/callback. Wpisany tam „slug” to client_id aplikacji.

KONFIGURACJA (zmienne środowiskowe - wygodne do testów bez przebudowy)
----------------------------------------------------------------------
  JELLYFISHPC_OAUTH_CLIENT_ID      client_id aplikacji OAuth w Appwrite
                                   (domyślnie DEFAULT_CLIENT_ID niżej albo plik
                                   oauth_client_id.txt obok programu)
  JELLYFISHPC_OAUTH_PORT           port odbiornika (domyślnie 53682); adres
                                   http://127.0.0.1:PORT/callback MUSI być
                                   zarejestrowany w aplikacji OAuth
  JELLYFISHPC_APPWRITE_CONSOLE     adres API konsoli (domyślnie
                                   https://cloud.appwrite.io/v1; do testów
                                   lokalnych: atrapa serwera)
  JELLYFISHPC_APPWRITE_REGION      region nowego projektu (domyślnie fra)
  JELLYFISHPC_APPWRITE_ENDPOINT_TEMPLATE  awaryjny szablon adresu API projektu,
                                   gdy Appwrite nie poda `endpoint`
                                   (domyślnie https://{region}.cloud.appwrite.io/v1)
  JELLYFISHPC_APPWRITE_ORIGIN      opcjonalny nagłówek Origin (jak --origin w
                                   appwrite_probe_v5.py)
"""

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import appwrite_http as http
import appwrite_direct as ad
import broker_client
import appwrite_schema as S
import browser_open
import debug_log
import lang
import paths
from version import APP_VERSION

# client_id aplikacji OAuth „JellyfishPC” z zakładki Marketplace organizacji
# Appwrite. NIE jest tajny (to klient publiczny, bez sekretu).
DEFAULT_CLIENT_ID = "6ac9f2d5002816863b92"

CONSOLE = os.environ.get("JELLYFISHPC_APPWRITE_CONSOLE", "https://cloud.appwrite.io/v1").rstrip("/")
OAUTH = CONSOLE + "/oauth2/console"
PROJECT_REGION = os.environ.get("JELLYFISHPC_APPWRITE_REGION", "fra")
ENDPOINT_TEMPLATE = os.environ.get("JELLYFISHPC_APPWRITE_ENDPOINT_TEMPLATE",
                                   "https://{region}.cloud.appwrite.io/v1")
PROJECT_NAME = "Jellyfish Parental Controls Database"
_PROJECT_CREATE_LOCK = threading.Lock()

try:
    LOOPBACK_PORT = int(os.environ.get("JELLYFISHPC_OAUTH_PORT", "53682"))
except ValueError:
    LOOPBACK_PORT = 53682

# Zakresy - jak SCOPES_BASE + SCOPES_CREATE + SCOPES_FULL w appwrite_probe_v5.py.
SCOPES = (
    "openid profile email organization:organization.read organization:projects.read"
    " organization:projects.write project:project.read project:project.write"
    " project:databases.read project:databases.write project:tables.read project:tables.write"
    " project:columns.read project:columns.write project:rows.read project:rows.write"
    " project:users.read project:users.write project:sessions.read project:sessions.write"
)

LOGIN_TIMEOUT_S = 300          # tyle czeka na zalogowanie/wybór organizacji w przeglądarce
ORG_CREATION_TIMEOUT_S = 10 * 60  # użytkownik może utworzyć organizację w otwartej konsoli
ORG_POLL_INTERVAL_S = 5.0
MAX_FINISH_S = 6 * 60          # tyle czasu na dokończenie konfiguracji projektu (ponawiane kroki)
POLL_INTERVAL_S = 5.0          # odstęp między kolejnymi próbami kroków końcowych
COLUMNS_MAX_WAIT_S = 120       # kolumny powstają asynchronicznie
HTTP_TIMEOUT_S = 30

USER_AGENT = f"JellyfishPC/{APP_VERSION}"
# Console IV opens organization creation from its home route via this query.
ORGANIZATION_CREATE_URL = "https://appwrite.io/?createOrg=true"


# ---------------------------------------------------------------------------
# Konfiguracja klienta OAuth
# ---------------------------------------------------------------------------

def get_client_id() -> str:
    """client_id aplikacji OAuth: zmienna środowiskowa, potem plik
    oauth_client_id.txt obok programu, potem DEFAULT_CLIENT_ID. client_id
    NIE jest tajny."""
    cid = os.environ.get("JELLYFISHPC_OAUTH_CLIENT_ID", "").strip()
    if cid:
        return cid
    try:
        with open(os.path.join(paths.APP_DIR, "oauth_client_id.txt"), encoding="utf-8") as f:
            cid = f.read().strip()
            if cid:
                return cid
    except OSError:
        pass
    return DEFAULT_CLIENT_ID


def redirect_uri(port: int = None) -> str:
    return f"http://127.0.0.1:{port or LOOPBACK_PORT}/callback"


# ---------------------------------------------------------------------------
# PKCE
# ---------------------------------------------------------------------------

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_pkce():
    """(code_verifier, code_challenge) - S256, 64 znaki z CSPRNG."""
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


# ---------------------------------------------------------------------------
# HTTP do Appwrite
# ---------------------------------------------------------------------------

def _request(method: str, url: str, *, headers=None, json_body=None, form=None):
    """-> (status, data). `data` to sparsowany JSON albo tekst. status 0 =
    błąd sieci (wtedy data to opis błędu)."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **http.origin_header()}
    if headers:
        hdrs.update(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            status, text = resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # sieć, DNS, SSL, timeout
        return 0, str(e)
    try:
        return status, json.loads(text) if text else {}
    except ValueError:
        return status, text


def _ok(status: int) -> bool:
    return 200 <= status < 300


def _short(data, n: int = 160) -> str:
    return (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))[:n]


def _oauth_get(path: str, token: str):
    return _request("GET", f"{OAUTH}{path}", headers={"Authorization": f"Bearer {token}"})


def _proj(method: str, project: dict, path: str, token: str, body=None):
    """Wywołanie API PROJEKTU tokenem OAuth (jak call(..., hdr, ...) w full_test
    z appwrite_probe_v5.py): X-Appwrite-Project + Authorization: Bearer."""
    return _request(method, project["endpoint"].rstrip("/") + path,
                    headers={"X-Appwrite-Project": project["id"],
                             "Authorization": f"Bearer {token}"},
                    json_body=body)


# ---------------------------------------------------------------------------
# Lokalny odbiornik na 127.0.0.1
# ---------------------------------------------------------------------------

_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>Jellyfish Parental Controls</title>
<style>
body{{font-family:system-ui,Segoe UI,sans-serif;background:#0f1115;color:#eaeaf0;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.card{{max-width:460px;padding:32px;border-radius:16px;background:#181b22;
box-shadow:0 8px 30px rgba(0,0,0,.4);text-align:center}}
a.btn{{display:block;margin-top:10px;padding:10px 18px;border-radius:8px;
background:#fd366e;color:#fff;text-decoration:none;font-weight:600}}
.err{{color:#ff6b6b}}
.notice{{margin-top:20px;padding:14px 16px;border:1px solid #795b28;
border-radius:12px;background:#282315;color:#ffe4a3;text-align:left;
font-size:14px;line-height:1.5}}
.notice strong{{display:block;margin-bottom:4px;color:#fff0c2}}
</style></head><body><div class="card">{body}</div></body></html>"""


def _page(body: str) -> bytes:
    return _PAGE.format(body=body).encode("utf-8")


_OK_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="28" height="28" fill="#22c55e" style="vertical-align:-6px;margin-right:8px"><path d="M128,24A104,104,0,1,0,232,128,104.11,104.11,0,0,0,128,24Zm45.66,85.66-56,56a8,8,0,0,1-11.32,0l-24-24a8,8,0,0,1,11.32-11.32L112,148.69l50.34-50.35a8,8,0,0,1,11.32,11.32Z"/></svg>'  # Phosphor "check-circle" (fill)


def _page_ok() -> bytes:
    return _page("<h3>" + _OK_SVG + html.escape(lang.t('sbw_page_ok_title')) + "</h3>"
                 f"<p>{html.escape(lang.t('sbw_page_ok_body'))}</p>"
                 f"<div class=\"notice\"><strong>{html.escape(lang.t('appwrite_logout_note_title'))}</strong>"
                 f"{html.escape(lang.t('appwrite_child_logout_note'))}</div>")


def _page_error(title_key: str, detail: str = "") -> bytes:
    extra = f"<p>{html.escape(detail)}</p>" if detail else ""
    return _page(f"<h3 class=\"err\">{html.escape(lang.t(title_key))}</h3>{extra}"
                 f"<p>{html.escape(lang.t('sbw_page_back_to_app'))}</p>")


def _page_organization_setup() -> bytes:
    """Directs the browser to Appwrite organization creation while Jellyfish polls."""
    url = html.escape(ORGANIZATION_CREATE_URL, quote=True)
    body = (
        f"<h3>{html.escape(lang.t('sbw_page_create_org_title'))}</h3>"
        f"<p>{html.escape(lang.t('sbw_page_create_org_body'))}</p>"
        f'<a class="btn" href="{url}">{html.escape(lang.t("sbw_page_create_org_button"))}</a>'
        f"<p>{html.escape(lang.t('sbw_page_create_org_return'))}</p>"
        f'<script>window.setTimeout(function(){{window.location.href="{url}";}},1200);</script>'
    )
    return _page(body)


class _CallbackServer:
    """Mały odbiornik na 127.0.0.1: /callback (kod z logowania) i /pick
    (wybór organizacji). Przyjmuje WYŁĄCZNIE żądania z Host 127.0.0.1:PORT
    (ochrona przed DNS-rebinding) i tylko z poprawnym `state`."""

    def __init__(self, port: int, state: str):
        self.port = port
        self.state = state
        self.code = None
        self.error = None
        self.callback_event = threading.Event()   # przyszedł /callback (kod albo błąd)
        self.page_ready = threading.Event()       # główny wątek ustawił odpowiedź dla /callback
        self.page_bytes = _page_ok()
        self.page_status = 200
        self.allowed_orgs = None                  # None = wybór organizacji nie jest teraz oczekiwany
        self.picked_org = None
        self.picked_event = threading.Event()
        self.allowed_projects = None
        self.picked_project = None
        self.picked_project_event = threading.Event()
        self._code_used = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # cisza - nie logujemy żądań (zawierają kod)
                pass

            def _send(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                host = (self.headers.get("Host") or "").strip().lower()
                if host not in (f"127.0.0.1:{owner.port}",):
                    self._send(403, _page_error("sbw_page_err_title"))
                    return
                u = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(u.query)
                state = (q.get("state") or [""])[0]
                state_ok = hmac.compare_digest(state.encode(), owner.state.encode())

                if u.path == "/callback":
                    if not state_ok:
                        self._send(400, _page_error("sbw_page_err_title"))
                        return
                    err = (q.get("error_description") or q.get("error") or [None])[0]
                    if err:
                        owner.error = "cancelled"
                        owner.callback_event.set()
                        self._send(400, _page_error("sbw_page_cancel_title"))
                        return
                    code = (q.get("code") or [""])[0]
                    if not code or owner._code_used:
                        self._send(400, _page_error("sbw_page_err_title"))
                        return
                    owner._code_used = True        # kod jest jednorazowy - powtórka odrzucona
                    owner.code = code
                    owner.callback_event.set()
                    owner.page_ready.wait(60)
                    self._send(owner.page_status, owner.page_bytes)
                    return

                if u.path == "/pick":
                    org = (q.get("org") or [""])[0]
                    if (not state_ok or owner.allowed_orgs is None
                            or org not in owner.allowed_orgs or owner.picked_org):
                        self._send(400, _page_error("sbw_page_err_title"))
                        return
                    owner.picked_org = org
                    owner.picked_event.set()
                    self._send(200, _page_ok())
                    return

                if u.path == "/pick_project":
                    project_id = (q.get("project") or [""])[0]
                    if (not state_ok or owner.allowed_projects is None
                            or project_id not in owner.allowed_projects
                            or owner.picked_project):
                        self._send(400, _page_error("sbw_page_err_title"))
                        return
                    owner.picked_project = project_id
                    owner.picked_project_event.set()
                    self._send(200, _page_ok())
                    return

                self._send(404, _page_error("sbw_page_err_title"))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True

    def start(self):
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()

    def close(self):
        """Zamyka odbiornik NATYCHMIAST (port od razu wolny na ponowną próbę).
        Odpowiedzi już przyjętych żądań dokończą się w swoich wątkach."""
        self.page_ready.set()      # zwolnij ewentualnie czekający handler /callback
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass

    def set_page(self, body: bytes, status: int = 200):
        self.page_bytes = body
        self.page_status = status
        self.page_ready.set()


def _org_picker_page(state: str, orgs: list) -> bytes:
    links = "".join(
        f'<a class="btn" href="/pick?state={urllib.parse.quote(state)}&org='
        f'{urllib.parse.quote(str(o["id"]))}">{html.escape(str(o.get("name") or o["id"]))}</a>'
        for o in orgs)
    return _page(f"<h3>{html.escape(lang.t('sbw_page_choose_title'))}</h3>"
                 f"<p>{html.escape(lang.t('sbw_page_choose_body'))}</p>{links}")


def _project_picker_page(state: str, projects: list) -> bytes:
    links = "".join(
        f'<a class="btn" href="/pick_project?state={urllib.parse.quote(state)}&project='
        f'{urllib.parse.quote(str(p.get("$id") or p.get("id") or ""))}">'
        f'{html.escape(str(p.get("name") or p.get("$id") or p.get("id") or ""))}</a>'
        for p in projects if p.get("$id") or p.get("id"))
    return _page(
        f"<h3>{html.escape(lang.t('sbw_page_choose_project_title'))}</h3>"
        f"<p>{html.escape(lang.t('sbw_page_choose_project_body'))}</p>{links}")


# ---------------------------------------------------------------------------
# Konfiguracja projektu: baza, tabele, kolumny, wiersze startowe, konto
# ---------------------------------------------------------------------------

def _create_project(token: str, org_id: str):
    """Create one project, verifying ambiguous failures before another POST."""
    bearer = {"Authorization": f"Bearer {token}", "X-Appwrite-Project": "console"}
    variants = [
        ("A", {**bearer, "X-Appwrite-Organization": org_id},
         {"projectId": "unique()", "name": PROJECT_NAME, "region": PROJECT_REGION}),
        ("B", bearer,
         {"projectId": "unique()", "name": PROJECT_NAME, "teamId": org_id, "region": PROJECT_REGION}),
    ]
    with _PROJECT_CREATE_LOCK:
        existing = _find_named_projects(_list_projects(token))
        if len(existing) == 1:
            debug_log.log("appwrite_local_oauth.create_project",
                          detail="reusing project found immediately before create")
            return existing[0]
        if len(existing) > 1:
            debug_log.log("appwrite_local_oauth.create_project",
                          detail="multiple Jellyfish projects found; refusing another create")
            return None

        for index, (label, headers, body) in enumerate(variants):
            status, data = _request(
                "POST", f"{CONSOLE}/projects",
                headers=headers, json_body=body)
            if _ok(status) and isinstance(data, dict) and data.get("$id"):
                debug_log.log(
                    "appwrite_local_oauth.create_project",
                    detail=f"variant {label}: OK")
                return data

            debug_log.log(
                "appwrite_local_oauth.create_project",
                detail=f"variant {label}: HTTP {status} {_short(data, 200)}")

            # A request may have created the project even if its response was
            # lost or malformed. Always re-check before any fallback POST.
            existing = _find_named_projects(_list_projects(token))
            if len(existing) == 1:
                debug_log.log(
                    "appwrite_local_oauth.create_project",
                    detail="reusing project found after create response failure")
                return existing[0]
            if len(existing) > 1:
                debug_log.log(
                    "appwrite_local_oauth.create_project",
                    detail="multiple projects found after create response failure")
                return None

            # Only a clear request-validation rejection is safe to retry with
            # the alternate organization parameter. Timeouts and server errors
            # are ambiguous; never issue a second create request for them.
            scope_rejection = (
                status == 401
                and isinstance(data, dict)
                and data.get("type") == "general_unauthorized_scope"
                and "projects.write" in str(data.get("message", "")).lower()
            )
            if index == 0 and (
                    status in (400, 415, 422) or scope_rejection):
                continue
            return None
    return None


def _project_info(p: dict) -> dict:
    """Obiekt projektu z konsoli -> {"id", "name", "endpoint"}."""
    endpoint = (p.get("endpoint") or "").rstrip("/")
    if not endpoint:
        endpoint = ENDPOINT_TEMPLATE.format(region=p.get("region") or PROJECT_REGION).rstrip("/")
    return {"id": p.get("$id") or p.get("id"), "name": p.get("name"), "endpoint": endpoint}


def _list_projects(token: str) -> list:
    """Return every project visible to this OAuth grant.

    A failed or partial listing must not look like an empty account: doing so
    makes the setup wizard create another project on the next connection.
    """
    projects = []
    seen_ids = set()
    offset = 0
    page_size = 100
    while True:
        query = urllib.parse.urlencode({"limit": page_size, "offset": offset})
        status, data = _oauth_get(f"/projects?{query}", token)
        if status != 200 or not isinstance(data, dict):
            raise RuntimeError(
                f"Unable to list Appwrite projects: HTTP {status} {_short(data)}")
        page = [p for p in (data.get("projects") or []) if isinstance(p, dict)]
        previous_count = len(projects)
        for project in page:
            project_id = project.get("$id") or project.get("id")
            if project_id and project_id not in seen_ids:
                seen_ids.add(project_id)
                projects.append(project)
        total = data.get("total")
        if isinstance(total, int):
            if offset + len(page) >= total:
                break
            if not page or len(projects) == previous_count:
                raise RuntimeError("Appwrite project listing did not advance")
        elif len(page) < page_size:
            break
        elif len(projects) == previous_count:
            raise RuntimeError("Appwrite project listing did not advance")
        offset += len(page)
    return projects


def _find_existing_project(projects: list, hint: dict = None):
    hint_id = (hint or {}).get("project_id")
    if hint_id:
        for project in projects:
            if (project.get("$id") or project.get("id")) == hint_id:
                return project
    named = _find_named_projects(projects)
    return named[0] if len(named) == 1 else None


def _find_named_projects(projects: list) -> list:
    return [
        project for project in projects
        if str(project.get("name") or "").strip().casefold()
        == PROJECT_NAME.casefold()
    ]


def _project_candidates(projects: list) -> list:
    named = _find_named_projects(projects)
    return named if named else list(projects)


def _get_project(token: str, project_id: str):
    path = "/projects/" + urllib.parse.quote(str(project_id), safe="")
    status, data = _oauth_get(path, token)
    if status == 200 and isinstance(data, dict):
        return data
    if status in (401, 403, 404):
        return None
    raise RuntimeError(
        f"Unable to read configured Appwrite project: HTTP {status} {_short(data)}")


def _organizations_from_response(data) -> list:
    if not isinstance(data, dict):
        return []
    return [
        {"id": str(org.get("$id")), "name": org.get("name") or org.get("$id")}
        for org in (data.get("organizations") or [])
        if isinstance(org, dict) and org.get("$id")
    ]


def _fetch_organizations(token: str):
    status, data = _oauth_get("/organizations", token)
    return status, _organizations_from_response(data)


def _wait_for_organization(token: str, stop: dict, timeout: float = None,
                           poll_interval: float = None) -> list:
    """Wait for Appwrite to expose an organization created in its console."""
    timeout = ORG_CREATION_TIMEOUT_S if timeout is None else timeout
    poll_interval = ORG_POLL_INTERVAL_S if poll_interval is None else poll_interval
    deadline = time.monotonic() + timeout
    while not stop["stop"]:
        status, orgs = _fetch_organizations(token)
        if status == 200 and orgs:
            return orgs
        if status != 200:
            debug_log.log("appwrite_local_oauth.organizations",
                          detail=f"oczekiwanie na organizacje: HTTP {status}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        _sleep(min(poll_interval, remaining), stop)
    return []


class _Permanent(Exception):
    """Błąd, którego PONAWIANIE nie naprawi (wstrzymany projekt, limit planu,
    brak uprawnień...). Pętla kończąca konfigurację przerywa od razu z
    czytelnym komunikatem zamiast ponawiać przez kilka minut."""
    def __init__(self, kind: str, lang_key: str):
        super().__init__(kind)
        self.kind = kind
        self.lang_key = lang_key


# typ błędu Appwrite -> klucz komunikatu dla użytkownika
_PERMANENT_TYPES = {
    "project_paused": "sbw_err_project_paused",
    "additional_resource_not_allowed": "sbw_err_plan_limit",
    "project_not_found": "sbw_err_project_missing",
    "general_unauthorized_scope": "sbw_err_unauthorized",
    "user_unauthorized": "sbw_err_unauthorized",
}
# „project_not_found” tuż po utworzeniu projektu bywa chwilowe (API jeszcze go nie widzi)
_PROJECT_NOT_FOUND_GRACE_S = 45


def _step(status: int, data, what: str, ok_extra=(409,)) -> bool:
    """Krok konfiguracji uznajemy za zrobiony, gdy HTTP 2xx albo 409 (już istnieje).
    Błędy trwałe (patrz _PERMANENT_TYPES) rzucają _Permanent."""
    if _ok(status) or status in ok_extra:
        return True
    debug_log.log("appwrite_local_oauth.setup", detail=f"{what}: HTTP {status} {_short(data, 300)}")
    err_type = data.get("type") if isinstance(data, dict) else None
    if err_type in _PERMANENT_TYPES:
        raise _Permanent(err_type, _PERMANENT_TYPES[err_type])
    return False


def _setup_schema(project: dict, token: str, st: dict) -> None:
    """Baza -> tabele -> kolumny -> (czekanie na kolumny) -> wiersze startowe.
    Idempotentne (409 = już jest), więc można je ponawiać po częściowej porażce.
    Rzuca RuntimeError, gdy któryś krok jeszcze się nie udał (pętla ponowi)."""
    db = S.DATABASE_ID
    if not st.get("db"):
        status, d = _proj("GET", project, f"/tablesdb/{db}", token)
        if status == 404:
            status, d = _proj("POST", project, "/tablesdb", token,
                              {"databaseId": db, "name": S.DATABASE_NAME})
            if not _step(status, d, "create database"):
                raise RuntimeError(f"database not created yet (HTTP {status})")
        elif not _ok(status):
            _step(status, d, "check database", ok_extra=())
            raise RuntimeError(f"database not available yet (HTTP {status})")
        st["db"] = True

    done = st.setdefault("tables", set())
    for table in S.ALL_TABLES:
        if table in done:
            continue
        status, d = _proj("GET", project, f"/tablesdb/{db}/tables/{table}", token)
        if status == 404:
            status, d = _proj("POST", project, f"/tablesdb/{db}/tables", token, {
                "tableId": table, "name": table,
                "permissions": S.PERMISSIONS, "rowSecurity": False})
            if not _step(status, d, f"create table {table}"):
                raise RuntimeError(f"table {table} not created yet (HTTP {status})")
            columns = set()
        elif _ok(status):
            status, d = _proj("GET", project, f"/tablesdb/{db}/tables/{table}/columns", token)
            if not _ok(status):
                _step(status, d, f"check columns for {table}", ok_extra=())
                raise RuntimeError(f"columns for {table} not available yet (HTTP {status})")
            columns = {
                column.get("key")
                for column in (d.get("columns") or [])
                if isinstance(column, dict)
            }
        else:
            _step(status, d, f"check table {table}", ok_extra=())
            raise RuntimeError(f"table {table} not available yet (HTTP {status})")

        for kind, key, params in S.SCHEMA[table]:
            if key in columns:
                continue
            status, d = _proj("POST", project, f"/tablesdb/{db}/tables/{table}/columns/{kind}",
                              token, S.column_body(kind, key, params))
            if not _step(status, d, f"create column {table}.{key}"):
                raise RuntimeError(f"column {table}.{key} not created yet (HTTP {status})")
        done.add(table)

    # kolumny powstają asynchronicznie - czekamy, aż wszystkie będą „available”
    if not st.get("columns_ready"):
        st.setdefault("columns_started", time.time())
        pending = []
        for table in S.ALL_TABLES:
            status, d = _proj("GET", project, f"/tablesdb/{db}/tables/{table}/columns", token)
            cols = (d.get("columns") if isinstance(d, dict) else None) or []
            have = {c.get("key"): c.get("status") for c in cols if isinstance(c, dict)}
            for _kind, key, _p in S.SCHEMA[table]:
                if have.get(key) != "available":
                    pending.append(f"{table}.{key}")
        if pending:
            if time.time() - st["columns_started"] > COLUMNS_MAX_WAIT_S:
                raise _Abort(f"{lang.t('sbw_account_setup_failed')}\n(columns: {', '.join(pending[:4])})")
            raise RuntimeError(f"columns not available yet: {pending[:3]}")
        st["columns_ready"] = True

    seeded = st.setdefault("seeded", set())
    for table, data in S.SEED_ROWS.items():
        if table in seeded:
            continue
        status, d = _proj("GET", project,
                          f"/tablesdb/{db}/tables/{table}/rows/{S.SINGLETON_ID}", token)
        if status == 404:
            status, d = _proj("POST", project, f"/tablesdb/{db}/tables/{table}/rows", token,
                              {"rowId": S.SINGLETON_ID, "data": data})
            if not _step(status, d, f"seed row {table}"):
                raise RuntimeError(f"seed row {table} not created yet (HTTP {status})")
        elif not _ok(status):
            _step(status, d, f"check seed row {table}", ok_extra=())
            raise RuntimeError(f"seed row {table} not available yet (HTTP {status})")
        seeded.add(table)


def _random_password() -> str:
    return "Jf" + _b64url(secrets.token_bytes(24)) + "!9"


def _provision(project: dict, token: str, hint: dict, keep_password: bool = False) -> dict:
    """Zakłada/odnawia użytkownika projektu i sesję. W aplikacji robi to BROKER
    (hasło i sesja nie trafiają do procesu aplikacji - dostajemy tylko uchwyt);
    w trybie „direct” (testy) robimy to lokalnie."""
    hint = hint or {}
    hint_user = hint.get("user_id", "") if hint.get("project_id") == project["id"] else ""
    if ad.get_mode() == "broker":
        got = broker_client.aw_provision_account(project["endpoint"], project["id"], token,
                                                 S.DATABASE_ID, hint_user, keep_password)
        return {"user_id": got["account_user_id"], "expires_at": got["session_expires_at"],
                "handle": got["handle"]}
    got = ad.provision_account(project["endpoint"], project["id"], token, hint_user, keep_password)
    return {"user_id": got["account_user_id"], "expires_at": got["session_expires_at"], "secrets": got}


# ---------------------------------------------------------------------------
# Główny przepływ
# ---------------------------------------------------------------------------

class _Abort(Exception):
    """Przerwanie przepływu z gotowym komunikatem dla użytkownika."""


def _wait(event: threading.Event, timeout: float, stop: dict) -> bool:
    """Czeka na `event` krótkimi kawałkami (żeby stop_flag działał od razu)."""
    end = time.time() + timeout
    while not stop["stop"] and time.time() < end:
        if event.wait(0.3):
            return True
    return False


def _sleep(seconds: float, stop: dict) -> None:
    end = time.time() + seconds
    while not stop["stop"] and time.time() < end:
        time.sleep(min(0.3, max(0.0, end - time.time())))


def _exchange_code(client_id: str, code: str, verifier: str, redirect: str):
    """Wymiana kodu na token SAMYM PKCE (klient publiczny, bez client_secret).
    Najpierw formularz; jeśli serwer odrzuci (400/415/422) - ten sam ładunek
    jako JSON (jak w appwrite_probe_v5.py)."""
    payload = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
               "client_id": client_id, "code_verifier": verifier}
    status, tok = _request("POST", f"{OAUTH}/token", form=payload)
    if status in (400, 415, 422) and not (isinstance(tok, dict) and tok.get("access_token")):
        status2, tok2 = _request("POST", f"{OAUTH}/token", json_body=payload)
        if status2 == 200:
            return status2, tok2
    return status, tok


def _run(client_id: str, on_update, on_done, on_error, stop: dict, hint: dict = None,
         keep_password: bool = False) -> None:
    state = secrets.token_urlsafe(24)
    verifier, challenge = make_pkce()
    redirect = redirect_uri()
    server = None
    access_token = None
    try:
        # 1) odbiornik na 127.0.0.1
        try:
            server = _CallbackServer(LOOPBACK_PORT, state)
        except OSError as e:
            raise _Abort(f"{lang.t('sbw_err_port_in_use')}\n({e})")
        server.start()

        # 2) logowanie / zgoda w przeglądarce użytkownika
        on_update("awaiting_callback")
        auth_url = f"{OAUTH}/authorize?" + urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        if not browser_open.open_url(auth_url):
            raise _Abort(lang.t("sbw_err_generic") + "\n(browser)")

        if not _wait(server.callback_event, LOGIN_TIMEOUT_S, stop):
            if stop["stop"]:
                return
            raise _Abort(lang.t("sbw_err_login_timeout"))
        if server.error:
            raise _Abort(lang.t("sbw_err_cancelled"))

        # 3) kod -> token (PKCE)
        status, tok = _exchange_code(client_id, server.code, verifier, redirect)
        if status != 200 or not isinstance(tok, dict) or not tok.get("access_token"):
            server.set_page(_page_error("sbw_page_err_title", f"HTTP {status}"), 500)
            debug_log.log("appwrite_local_oauth.token_exchange", detail=f"HTTP {status}: {_short(tok, 300)}")
            raise _Abort(f"{lang.t('sbw_err_generic')}\n(token: HTTP {status} {_short(tok, 120)})")
        access_token = tok["access_token"]
        tok = None   # refresh_token nie jest nam potrzebny - nie trzymamy go

        # 4) organizacje i projekty dostępne w grancie
        s_org, orgs = _fetch_organizations(access_token)
        if s_org != 200:
            server.set_page(_page_error("sbw_page_err_title", f"HTTP {s_org}"), 500)
            raise _Abort(f"{lang.t('sbw_err_generic')}\n(organizations: HTTP {s_org})")
        granted = _list_projects(access_token)

        # Reuse the already configured project first; never interpret a failed
        # project listing as an empty account and create a replacement.
        project = _find_existing_project(granted, hint)
        hinted_id = (hint or {}).get("project_id")
        if project is None and hinted_id:
            project = _get_project(access_token, hinted_id)
        named_projects = _find_named_projects(granted) if project is None else []
        candidates = _project_candidates(granted) if project is None else []
        if project is None and len(named_projects) == 1:
            project = named_projects[0]
        elif project is None and candidates:
            on_update("awaiting_existing_project")
            server.allowed_projects = {
                str(p.get("$id") or p.get("id"))
                for p in candidates if p.get("$id") or p.get("id")
            }
            server.set_page(_project_picker_page(state, candidates))
            if not _wait(server.picked_project_event, LOGIN_TIMEOUT_S, stop):
                if stop["stop"]:
                    return
                raise _Abort(lang.t("sbw_err_login_timeout"))
            project = next(
                (p for p in candidates
                 if (p.get("$id") or p.get("id")) == server.picked_project),
                None)

        # 5) reuse the configured/Jellyfish project, otherwise create one.
        if project is None:
            if not orgs:
                server.set_page(_page_organization_setup())
                on_update("awaiting_organization")
                orgs = _wait_for_organization(access_token, stop)
                if stop["stop"]:
                    return
                if not orgs:
                    raise _Abort(lang.t("sbw_err_no_orgs"))
            org_id = None
            if len(orgs) == 1:
                org_id = orgs[0]["id"]
                server.set_page(_page_ok())
            elif len(orgs) > 1:
                on_update("awaiting_project")
                server.allowed_orgs = {o["id"] for o in orgs}
                server.set_page(_org_picker_page(state, orgs))
                if not _wait(server.picked_event, LOGIN_TIMEOUT_S, stop):
                    if stop["stop"]:
                        return
                    raise _Abort(lang.t("sbw_err_login_timeout"))
                org_id = server.picked_org
            else:
                server.set_page(_page_ok())

            on_update("provisioning")
            created = _create_project(access_token, org_id) if org_id else None
            if created:
                project = created
            else:
                raise _Abort(f"{lang.t('sbw_err_create_failed')}")
        if not project or not (project.get("$id") or project.get("id")):
            raise _Abort(lang.t("sbw_err_create_failed"))
        project = _project_info(project)
        server.set_page(_page_ok())
        on_update("provisioning")

        # 6) kończenie konfiguracji - ponawiane, bo tuż po utworzeniu projektu
        #    jego API potrafi jeszcze chwilę nie przyjmować żądań
        on_update("finishing")
        deadline = time.time() + MAX_FINISH_S
        st = {}
        last_err = ""
        while True:
            if stop["stop"]:
                return
            try:
                _setup_schema(project, access_token, st)
                if not st.get("prov"):
                    try:
                        st["prov"] = _provision(project, access_token, hint, keep_password)
                    except Exception as e:
                        if "forbidden" in str(e).lower():
                            # odmowa po stronie brokera (uprawnienia) - ponowienie nic nie zmieni
                            raise _Abort(lang.t("sbw_err_forbidden"))
                        st["prov_fails"] = st.get("prov_fails", 0) + 1
                        if st["prov_fails"] >= 3:
                            raise _Abort(f"{lang.t('sbw_account_setup_failed')}\n({str(e)[:160]})")
                        raise
                got = st["prov"]

                result = {
                    "project_url": project["endpoint"],
                    "project_id": project["id"],
                    "database_id": S.DATABASE_ID,
                    "account_user_id": got["user_id"],
                    "schema_applied": True,
                    "connected_via": "oauth",
                    "session_expires_at": int(got["expires_at"]),
                    "account_setup_error": None,
                }
                if got.get("handle"):
                    result["provision_handle"] = got["handle"]          # sekrety zostały u brokera
                else:
                    result["session"] = {k: got["secrets"].get(k) for k in ad.SECRET_FIELDS}
                access_token = None   # token OAuth - zapominamy
                server.close()        # port wolny ZANIM aplikacja dostanie wynik
                on_done(result)
                return
            except _Abort:
                raise
            except _Permanent as p:
                waited = time.time() - (deadline - MAX_FINISH_S)
                if p.kind == "project_not_found" and waited < _PROJECT_NOT_FOUND_GRACE_S:
                    last_err = "project_not_found (czekam, projekt dopiero powstal)"
                    debug_log.log("appwrite_local_oauth.finish_step", detail=last_err)
                else:
                    debug_log.log("appwrite_local_oauth.finish_step",
                                  detail=f"blad trwaly: {p.kind} - przerywam bez ponawiania")
                    raise _Abort(lang.t(p.lang_key))
            except Exception as e:
                last_err = str(e)
                debug_log.log("appwrite_local_oauth.finish_step", detail=last_err[:300])
            if time.time() > deadline:
                raise _Abort(f"{lang.t('sbw_account_setup_failed')}\n({last_err[:160]})")
            _sleep(POLL_INTERVAL_S, stop)

    except _Abort as a:
        if server is not None:
            server.close()
        on_error(str(a))
    except Exception as e:
        debug_log.log("appwrite_local_oauth._run", e)
        if server is not None:
            server.close()
        on_error(f"{lang.t('sbw_err_generic')}\n({str(e)[:160]})")
    finally:
        access_token = None
        if server is not None:
            server.close()     # idempotentne - także przy return po stop_flag


def start(on_update, on_done, on_error, hint: dict = None, keep_password: bool = False):
    """`hint` = {"project_id", "user_id"} bieżącego połączenia (jawne dane) -
    pozwala naprawić połączenie istniejącego użytkownika (nowe losowe hasło)
    bez zakładania nowego.
    Ten sam interfejs co dawne supabase_local_oauth.start: zwraca słownik
    stop_flag ({"stop": bool}) albo None, gdy nie udało się wystartować.
    Wszystko dzieje się w wątku w tle."""
    client_id = get_client_id()
    if not client_id:
        on_error(lang.t("sbw_no_client_id"))
        return None
    stop = {"stop": False}
    threading.Thread(target=_run, args=(client_id, on_update, on_done, on_error, stop, hint, keep_password),
                     daemon=True).start()
    return stop
