"""
fake_appwrite.py - lokalna ATRAPA Appwrite do testowania „Połącz z Appwrite” i
synchronizacji bez internetu i bez prawdziwego konta. Udaje:

  * konsolę OAuth: /v1/oauth2/console/authorize (302 na localhost, z weryfikacją
    PKCE przy wymianie), /token (formularz albo JSON), /organizations, /projects
    oraz POST /v1/projects (tworzenie projektu, warianty A/B jak w
    appwrite_probe_v5.py),
  * API projektu: /v1/tablesdb (baza, tabele, kolumny - z asynchronicznym
    statusem „processing” -> „available”, wiersze z WALIDACJĄ typów/rozmiarów
    i nieznanych pól), /v1/users, /v1/account/sessions/email (sekret sesji
    tylko w nagłówku X-Fallback-Cookies, tak jak na prawdziwym Appwrite Cloud),
  * Realtime: WebSocket /v1/realtime (connected -> authentication -> event,
    ping/pong), zdarzenia po każdej zmianie wiersza.

Uruchom:   python local_test/fake_appwrite.py [opcje]
Opcje:
  --port N              (domyślnie 54999)
  --orgs 1|2            ile organizacji ma „konto”
  --existing            w grancie jest już projekt „Jellyfish Parental Controls Database”
  --granted-other       w grancie jest inny projekt wybrany na ekranie zgody
  --no-create           tworzenie projektu tokenem OAuth jest odrzucane (403)
  --create-variant B    tworzenie działa tylko z teamId w body (wariant B)
  --create-outside-grant  nowy projekt NIE pojawia się na liście grantu
  --flaky N             pierwsze N żądań „create database” dostaje 503 (projekt jeszcze się budzi)
  --column-delay S      po ilu sekundach kolumny stają się „available” (domyślnie 1.0)
  --legacy-queries      odrzuca JSON-owy zapis zapytań (queries[]) - tylko tekstowy
  --json-only-token     /token odrzuca formularz (415) - tylko JSON
Podgląd: http://127.0.0.1:PORT/_log  oraz /_state
Sterowanie: POST /_expire_sessions  (unieważnia wszystkie sesje -> 401)
"""
import argparse
import gzip
import os
import base64
import hashlib
import json
import re
import secrets
import struct
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=54999)
ap.add_argument("--orgs", type=int, default=1)
ap.add_argument("--existing", action="store_true")
ap.add_argument("--existing-database", action="store_true")
ap.add_argument("--granted-other", action="store_true")
ap.add_argument("--no-create", action="store_true")
ap.add_argument("--create-variant", default="any")
ap.add_argument("--create-outside-grant", action="store_true")
ap.add_argument("--flaky", type=int, default=0)
ap.add_argument("--column-delay", type=float, default=1.0)
ap.add_argument("--legacy-queries", action="store_true")
ap.add_argument("--json-only-token", action="store_true")
ARGS = ap.parse_args()

PROJECT_NAME = "Jellyfish Parental Controls Database"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
ENDPOINT = f"http://127.0.0.1:{ARGS.port}/v1"

LOCK = threading.RLock()
CODES = {}            # code -> {challenge, redirect, client_id}
TOKENS = set()
ORGS = [{"$id": "org-aaa", "name": "Org A"}, {"$id": "org-bbb", "name": "Org B"}][:ARGS.orgs]
PROJECTS = {}         # pid -> {"$id","name","endpoint","teamId","region"}
GRANT = []            # pid list widoczne w grancie
DBS = {}              # pid -> {dbid: {"name", "tables": {tid: {...}}}}
USERS = {}            # pid -> {email: {"id","password"}}
SESSIONS = {}         # secret -> {"pid","user","expire"}
SUBS = []             # subskrypcje WebSocket
TOKENS_USER = {}      # (pid, userId) -> jednorazowy sekret tokenu
LOG = []
COUNTS = {"pw_reset": 0, "token_mint": 0, "connections": 0, "db_create": 0, "db_create_503": 0, "project_create": 0, "login": 0}


def _proj(pid, name=PROJECT_NAME, team="org-aaa"):
    return {"$id": pid, "name": name, "endpoint": ENDPOINT, "teamId": team, "region": "fra"}


if ARGS.existing or ARGS.existing_database:
    PROJECTS["existingref"] = _proj("existingref")
    GRANT.append("existingref")
if ARGS.existing_database:
    DBS["existingref"] = {
        "jellyfish_pc": {
            "name": "Jellyfish Parental Controls",
            "tables": {
                "children": {
                    "cols": {
                        "device_id": {"kind": "string", "required": True, "size": 128,
                                      "default": None, "available_at": time.time() - 1},
                    },
                    "rows": {"kept-child": {"device_id": "kept-child"}},
                    "perms": [],
                },
                "fun_facts_sync": {
                    "cols": {
                        "enabled": {"kind": "boolean", "required": False, "size": 0,
                                    "default": True, "available_at": time.time() - 1},
                    },
                    "rows": {"1": {"enabled": False, "facts": '["keep this data"]'}},
                    "perms": [],
                },
            },
        },
    }
if ARGS.granted_other:
    PROJECTS["pickedproj"] = _proj("pickedproj", name="My Empty Project")
    GRANT.append("pickedproj")


def b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def now_iso(offset=0):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000+00:00", time.gmtime(time.time() + offset))


# ------------------------------------------------------------------ WebSocket
def ws_send(conn, text):
    data = text.encode()
    n = len(data)
    head = bytes([0x81])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    with conn["lock"]:
        conn["wfile"].write(head + data)
        conn["wfile"].flush()


def ws_read(rfile):
    h = rfile.read(2)
    if len(h) < 2:
        return None, None
    op, n = h[0] & 0x0F, h[1] & 0x7F
    masked = bool(h[1] & 0x80)
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    mask = rfile.read(4) if masked else b""
    payload = rfile.read(n)
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return op, payload


def broadcast(pid, db, table, row_id, action, row):
    chan = f"tablesdb.{db}.tables.{table}.rows"
    ev = {"type": "event", "data": {
        "events": [f"{chan}.{row_id}.{action}", f"{chan}.{row_id}", f"{chan}.*.{action}", f"{chan}.*",
                   f"tablesdb.{db}.tables.{table}", f"tablesdb.{db}"],
        "channels": [chan], "timestamp": now_iso(), "payload": row}}
    for s in list(SUBS):
        if s["pid"] == pid and s["authed"] and chan in s["channels"]:
            try:
                ws_send(s["conn"], json.dumps(ev))
            except Exception:
                pass


# ------------------------------------------------------------------ dane
def row_json(pid, db, table, rid, data):
    out = {"$id": rid, "$createdAt": data.get("_c"), "$updatedAt": now_iso(),
           "$permissions": [], "$databaseId": db, "$tableId": table}
    out.update({k: v for k, v in data.items() if not k.startswith("_")})
    return out


def validate(tbl, data, creating):
    now = time.time()
    for k, v in data.items():
        col = tbl["cols"].get(k)
        if col is None:
            return f"Unknown attribute: {k}"
        if now < col["available_at"]:
            return f"Attribute not available: {k}"
        kind = col["kind"]
        if v is None:
            if col["required"]:
                return f"Missing required attribute: {k}"
            continue
        ok = ((kind == "string" and isinstance(v, str) and len(v) <= col["size"])
              or (kind == "integer" and isinstance(v, int) and not isinstance(v, bool))
              or (kind == "float" and isinstance(v, (int, float)) and not isinstance(v, bool))
              or (kind == "boolean" and isinstance(v, bool)))
        if not ok:
            return f"Invalid type/size for {k} ({kind}): {type(v).__name__}"
    if creating:
        for k, col in tbl["cols"].items():
            if col["required"] and data.get(k) is None:
                return f"Missing required attribute: {k}"
    return None


# ------------------------------------------------------------------ HTTP
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        COUNTS["connections"] += 1

    def log_message(self, *a):
        pass

    # -- narzędzia
    def _body(self):
        raw = getattr(self, "_raw", b"")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0]
        if not raw:
            return {}, ctype
        if ctype == "application/json":
            try:
                return json.loads(raw), ctype
            except ValueError:
                return {}, ctype
        return dict(urllib.parse.parse_qsl(raw.decode())), ctype

    def _send(self, status, body=None, headers=None):
        raw = b"" if body is None else json.dumps(body).encode()
        gz = len(raw) > 400 and "gzip" in (self.headers.get("Accept-Encoding") or "") and not os.environ.get("FAKE_NO_GZIP")
        if gz:
            raw = gzip.compress(raw)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(raw)))
        pad = int(os.environ.get("FAKE_HEADER_PAD", "0"))
        if pad:
            self.send_header("X-Pad", "x" * pad)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _err(self, status, msg):
        self._send(status, {"message": msg, "code": status})

    def _bearer_ok(self):
        auth = self.headers.get("Authorization") or ""
        return auth.startswith("Bearer ") and auth[7:] in TOKENS

    def _session(self):
        sec = self.headers.get("X-Appwrite-Session") or ""
        s = SESSIONS.get(sec)
        pid = self.headers.get("X-Appwrite-Project")
        return s if s and s["pid"] == pid and s["expire"] > time.time() else None

    def _record(self, method, path):
        LOG.append({"m": method, "p": path, "ua": self.headers.get("User-Agent") or "",
                    "auth": self.headers.get("Authorization") or "",
                    "session": bool(self.headers.get("X-Appwrite-Session")),
                    "org": self.headers.get("X-Appwrite-Organization") or ""})

    # -- routing
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        self._record(method, path)
        # ciało czytamy ZAWSZE od razu (także przy odpowiedziach błędem) - inaczej
        # niewykorzystane bajty zostałyby na trwałym połączeniu jako „następne żądanie”
        n = int(self.headers.get("Content-Length") or 0)
        self._raw = self.rfile.read(n) if n else b""
        with LOCK:
            try:
                self._dispatch(method, path, qs)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _dispatch(self, method, path, qs):
        if path == "/_log":
            return self._send(200, {"log": LOG, "counts": COUNTS})
        if path == "/_state":
            return self._send(200, {"dbs": {p: {d: {"tables": {t: {"cols": list(tb["cols"]),
                                                                    "rows": tb["rows"]} for t, tb in db["tables"].items()}}
                                                 for d, db in dbs.items()} for p, dbs in DBS.items()},
                                    "users": {p: list(u) for p, u in USERS.items()}, "projects": list(PROJECTS)})
        if path == "/_set_password" and method == "POST":     # hook testowy: ktoś zmienił hasło w konsoli
            body, _ = self._body()
            for u in (USERS.get(body["pid"]) or {}).values():
                u["password"] = body["password"]
            return self._send(200, {"ok": True})
        if path == "/_expire_sessions" and method == "POST":
            SESSIONS.clear()
            return self._send(200, {"ok": True})

        if not path.startswith("/v1/"):
            return self._err(404, "not found")
        p = path[3:]

        # ---------------- konsola OAuth
        if p == "/oauth2/console/authorize" and method == "GET":
            q = {k: v[0] for k, v in qs.items()}
            if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
                return self._err(400, "PKCE required")
            code = "code-" + secrets.token_hex(8)
            CODES[code] = {"challenge": q["code_challenge"], "redirect": q["redirect_uri"],
                           "client_id": q.get("client_id"), "scope": q.get("scope", "")}
            LOG[-1]["scope"] = q.get("scope", "")
            loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q.get("state", "")})
            return self._send(302, None, {"Location": loc})
        if p == "/oauth2/console/token" and method == "POST":
            body, ctype = self._body()
            if ARGS.json_only_token and ctype != "application/json":
                return self._err(415, "unsupported media type")
            c = CODES.pop(body.get("code", ""), None)
            if not c or body.get("redirect_uri") != c["redirect"] or body.get("client_id") != c["client_id"]:
                return self._err(400, "invalid_grant")
            if b64url(hashlib.sha256((body.get("code_verifier") or "").encode()).digest()) != c["challenge"]:
                return self._err(400, "invalid_grant: PKCE")
            if body.get("client_secret") or "Authorization" in self.headers:
                return self._err(400, "public client must not send a secret")
            tok = "mgmt-access-" + secrets.token_hex(8)
            TOKENS.add(tok)
            return self._send(200, {"access_token": tok, "refresh_token": "mgmt-refresh-" + secrets.token_hex(6),
                                    "expires_in": 3600, "token_type": "Bearer", "scope": c["scope"]})
        if p in ("/oauth2/console/organizations", "/oauth2/console/projects") and method == "GET":
            if not self._bearer_ok():
                return self._err(401, "unauthorized")
            if p.endswith("organizations"):
                return self._send(200, {"total": len(ORGS), "organizations": ORGS})
            plist = [PROJECTS[i] for i in GRANT if i in PROJECTS]
            return self._send(200, {"total": len(plist), "projects": plist})
        if p == "/projects" and method == "POST":
            if not self._bearer_ok() or ARGS.no_create:
                return self._err(403, "project creation not allowed")
            body, _ = self._body()
            org_hdr = self.headers.get("X-Appwrite-Organization")
            team = body.get("teamId")
            variant = "A" if org_hdr else ("B" if team else None)
            if variant is None or (ARGS.create_variant not in ("any", variant)):
                return self._err(400, "bad variant")
            COUNTS["project_create"] += 1
            pid = f"proj{COUNTS['project_create']}"
            PROJECTS[pid] = _proj(pid, name=body.get("name"), team=org_hdr or team)
            if not ARGS.create_outside_grant:
                GRANT.append(pid)
            return self._send(201, PROJECTS[pid])

        # ---------------- API projektu
        pid = self.headers.get("X-Appwrite-Project")
        if p == "/account/sessions/email" and method == "POST":
            body, _ = self._body()
            user = (USERS.get(pid) or {}).get(body.get("email"))
            COUNTS["login"] += 1
            if not user or user["password"] != body.get("password"):
                return self._err(401, "Invalid credentials")
            sec = "sess-" + secrets.token_hex(int(os.environ.get("FAKE_SESSION_HEX", "16")) // 2)
            SESSIONS[sec] = {"pid": pid, "user": user["id"], "expire": time.time() + 365 * 86400}
            return self._send(201, {"$id": "s1", "userId": user["id"], "secret": "", "expire": now_iso(365 * 86400)},
                              {"X-Fallback-Cookies": json.dumps({f"a_session_{pid}": sec}),
                               "Set-Cookie": f"a_session_{pid}={sec}; Path=/; HttpOnly"})
        m_usr = re.match(r"^/users/([^/]+)$", p)
        if m_usr and method == "GET":
            if not self._bearer_ok():
                return self._err(401, "missing scope users.read")
            for em, u in (USERS.get(pid) or {}).items():
                if u["id"] == m_usr.group(1):
                    return self._send(200, {"$id": u["id"], "email": em})
            return self._err(404, "user not found")
        m_pw = re.match(r"^/users/([^/]+)/password$", p)
        if m_pw and method == "PATCH":
            if not self._bearer_ok():
                return self._err(401, "missing scope users.write")
            body, _ = self._body()
            for em, u in (USERS.get(pid) or {}).items():
                if u["id"] == m_pw.group(1):
                    if len(body.get("password", "")) < 8:
                        return self._err(400, "password too short")
                    u["password"] = body["password"]
                    COUNTS["pw_reset"] = COUNTS.get("pw_reset", 0) + 1
                    return self._send(200, {"$id": u["id"], "email": em})
            return self._err(404, "user not found")
        m_tok = re.match(r"^/users/([^/]+)/tokens$", p)
        if m_tok and method == "POST":
            if not self._bearer_ok():
                return self._err(401, "missing scope users.write")
            uid = m_tok.group(1)
            if not any(u["id"] == uid for u in (USERS.get(pid) or {}).values()):
                return self._err(404, "user not found")
            sec = "tok-" + secrets.token_hex(12)
            TOKENS_USER[(pid, uid)] = sec
            COUNTS["token_mint"] = COUNTS.get("token_mint", 0) + 1
            return self._send(201, {"userId": uid, "secret": sec})
        if p == "/account/sessions/token" and method == "POST":
            body, _ = self._body()
            if TOKENS_USER.pop((pid, body.get("userId")), None) != body.get("secret") or not body.get("secret"):
                return self._err(401, "Invalid token")
            sec = "sess-" + secrets.token_hex(int(os.environ.get("FAKE_SESSION_HEX", "16")) // 2)
            SESSIONS[sec] = {"pid": pid, "user": body["userId"], "expire": time.time() + 365 * 86400}
            return self._send(201, {"$id": "s2", "userId": body["userId"], "secret": "", "expire": now_iso(365 * 86400)},
                              {"X-Fallback-Cookies": json.dumps({f"a_session_{pid}": sec})})
        if p == "/realtime" and method == "GET":
            return self._realtime(qs)

        bearer, sess = self._bearer_ok(), self._session()
        if pid not in PROJECTS:
            return self._err(404, "project not found")
        if pid not in GRANT and bearer and not sess:
            return self._err(401, "project not in grant")
        if not (bearer or sess):
            return self._err(401, "user_unauthorized")

        if p == "/users" and method == "POST":
            if not bearer:
                return self._err(401, "missing scope users.write")
            body, _ = self._body()
            if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]+$", body.get("email", "")) or len(body.get("password", "")) < 8:
                return self._err(400, "invalid email/password")
            USERS.setdefault(pid, {})[body["email"]] = {"id": "u" + secrets.token_hex(6), "password": body["password"]}
            return self._send(201, {"$id": USERS[pid][body["email"]]["id"], "email": body["email"]})

        m = re.match(r"^/tablesdb(?:/([^/]+))?(?:/tables(?:/([^/]+))?(?:/(columns|rows)(?:/([^/]+))?(?:/([^/]+))?)?)?$", p)
        if not m:
            return self._err(404, "route not found: " + p)
        db_id, tid, sub, a, b = m.groups()
        dbs = DBS.setdefault(pid, {})

        if db_id is None:                                     # /tablesdb
            if method == "POST":
                if not bearer:
                    return self._err(401, "missing scope databases.write")
                body, _ = self._body()
                COUNTS["db_create"] += 1
                if COUNTS["db_create_503"] < ARGS.flaky:
                    COUNTS["db_create_503"] += 1
                    return self._err(503, "project is waking up")
                if body["databaseId"] in dbs:
                    return self._err(409, "database already exists")
                dbs[body["databaseId"]] = {"name": body.get("name"), "tables": {}}
                return self._send(201, {"$id": body["databaseId"]})
            return self._err(405, "method")
        db = dbs.get(db_id)
        if db is None:
            return self._err(404, "database not found")

        if p == f"/tablesdb/{db_id}" and method == "GET":
            return self._send(200, {"$id": db_id, "name": db.get("name", "")})

        if tid is None:                                       # /tablesdb/{db}/tables
            if method == "POST":
                if not bearer:
                    return self._err(401, "missing scope tables.write")
                body, _ = self._body()
                if body["tableId"] in db["tables"]:
                    return self._err(409, "table already exists")
                db["tables"][body["tableId"]] = {"cols": {}, "rows": {}, "perms": body.get("permissions") or []}
                return self._send(201, {"$id": body["tableId"]})
            if method == "GET":
                tables = [{"$id": table_id, "name": table_id}
                          for table_id in db["tables"]]
                return self._send(200, {"total": len(tables), "tables": tables})
            return self._err(405, "method")
        tbl = db["tables"].get(tid)
        if tbl is None:
            return self._err(404, "table not found")

        if sub is None and method == "GET":
            return self._send(200, {"$id": tid, "name": tid})

        if sub == "columns":
            if method == "POST" and a:                        # /columns/{kind}
                if not bearer:
                    return self._err(401, "missing scope columns.write")
                body, _ = self._body()
                if body["key"] in tbl["cols"]:
                    return self._err(409, "column already exists")
                if body.get("required") and body.get("default") is not None:
                    return self._err(400, "default not allowed for required column")
                if a == "string" and not body.get("size"):
                    return self._err(400, "size required")
                tbl["cols"][body["key"]] = {"kind": a, "required": bool(body.get("required")),
                                            "size": body.get("size", 0), "default": body.get("default"),
                                            "available_at": time.time() + ARGS.column_delay}
                return self._send(202, {"key": body["key"], "status": "processing"})
            if method == "GET":
                cols = [{"key": k, "status": "available" if time.time() >= c["available_at"] else "processing"}
                        for k, c in tbl["cols"].items()]
                return self._send(200, {"total": len(cols), "columns": cols})
            return self._err(405, "method")

        if sub == "rows":
            if a is None:                                     # /rows
                if method == "POST":
                    body, _ = self._body()
                    rid = body.get("rowId")
                    if rid == "unique()":
                        rid = uuid.uuid4().hex[:20]
                    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,35}$", rid or ""):
                        return self._err(400, f"invalid row id: {rid!r}")
                    if rid in tbl["rows"]:
                        return self._err(409, "row already exists")
                    data = dict(body.get("data") or {})
                    err = validate(tbl, data, True)
                    if err:
                        return self._err(400, err)
                    full = {k: c["default"] for k, c in tbl["cols"].items()}
                    full.update(data)
                    full["_c"] = now_iso()
                    tbl["rows"][rid] = full
                    out = row_json(pid, db_id, tid, rid, full)
                    broadcast(pid, db_id, tid, rid, "create", out)
                    return self._send(201, out)
                if method == "GET":
                    qlist = qs.get("queries[]") or []
                    limit, offset = 25, 0
                    for qq in qlist:
                        try:
                            d = json.loads(qq)
                            if ARGS.legacy_queries:
                                return self._err(400, "Invalid query")
                            if d["method"] == "limit":
                                limit = d["values"][0]
                            elif d["method"] == "offset":
                                offset = d["values"][0]
                        except ValueError:
                            mm = re.match(r"^(limit|offset)\((\d+)\)$", qq)
                            if not mm:
                                return self._err(400, "Invalid query")
                            if mm.group(1) == "limit":
                                limit = int(mm.group(2))
                            else:
                                offset = int(mm.group(2))
                    ids = list(tbl["rows"])[offset:offset + limit]
                    return self._send(200, {"total": len(tbl["rows"]),
                                            "rows": [row_json(pid, db_id, tid, i, tbl["rows"][i]) for i in ids]})
                return self._err(405, "method")
            rid = urllib.parse.unquote(a)
            if method == "GET":
                if rid not in tbl["rows"]:
                    return self._err(404, "row not found")
                return self._send(200, row_json(pid, db_id, tid, rid, tbl["rows"][rid]))
            if method == "PATCH":
                if rid not in tbl["rows"]:
                    return self._err(404, "row not found")
                body, _ = self._body()
                data = dict(body.get("data") or {})
                err = validate(tbl, data, False)
                if err:
                    return self._err(400, err)
                tbl["rows"][rid].update(data)
                out = row_json(pid, db_id, tid, rid, tbl["rows"][rid])
                broadcast(pid, db_id, tid, rid, "update", out)
                return self._send(200, out)
            if method == "DELETE":
                if rid not in tbl["rows"]:
                    return self._err(404, "row not found")
                out = row_json(pid, db_id, tid, rid, tbl["rows"].pop(rid))
                broadcast(pid, db_id, tid, rid, "delete", out)
                return self._send(204, None)
        return self._err(404, "route not found: " + p)

    # -- Realtime
    def _realtime(self, qs):
        pid = (qs.get("project") or [""])[0]
        channels = set(qs.get("channels[]") or [])
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            return self._err(400, "websocket required")
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.wfile.flush()
        conn = {"wfile": self.wfile, "lock": threading.Lock()}
        sub = {"pid": pid, "channels": channels, "authed": False, "conn": conn}
        SUBS.append(sub)
        self.close_connection = True
        LOCK.release()              # trzymamy blokadę tylko do handshake'u - pętla WS ma działać równolegle
        try:
            ws_send(conn, json.dumps({"type": "connected", "data": {"channels": sorted(channels), "user": {}}}))
            while True:
                op, payload = ws_read(self.rfile)
                if op is None or op == 0x8:
                    break
                if op != 0x1:
                    continue
                try:
                    msg = json.loads(payload.decode())
                except ValueError:
                    continue
                if msg.get("type") == "authentication":
                    s = SESSIONS.get((msg.get("data") or {}).get("session", ""))
                    if s and s["pid"] == pid and s["expire"] > time.time():
                        sub["authed"] = True
                        ws_send(conn, json.dumps({"type": "response", "data": {
                            "to": "authentication", "success": True, "user": {"$id": s["user"]}}}))
                    else:
                        ws_send(conn, json.dumps({"type": "error", "data": {"code": 1008, "message": "Session not found"}}))
                        break
                elif msg.get("type") == "ping":
                    ws_send(conn, json.dumps({"type": "pong"}))
        except Exception:
            pass
        finally:
            if sub in SUBS:
                SUBS.remove(sub)
            LOCK.acquire()          # przywróć blokadę, bo _route zwolni ją w `with`


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), H)
    srv.daemon_threads = True
    print(f"fake_appwrite na http://127.0.0.1:{ARGS.port}/v1", flush=True)
    srv.serve_forever()
