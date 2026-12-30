"""
appwrite_realtime.py - Appwrite Realtime (WebSocket) dla Jellyfisha.

Zamiast pytać bazę co kilka sekund „czy są nowe komendy?”, apka trzyma jedno
połączenie WebSocket z Appwrite Realtime i dostaje zmiany wierszy w tabelach
w momencie, gdy tylko się zdarzą (rodzic klika „dodaj 15 minut” -> dziecko
dostaje to w ułamku sekundy). Odpowiednik dawnego supabase_realtime.py.

BEZ ZEWNĘTRZNYCH ZALEŻNOŚCI
---------------------------
Klient WebSocket (RFC 6455) jest napisany tu, na samej bibliotece
standardowej (socket + ssl + select) - nic nie trzeba doinstalowywać ani
zmieniać w PyInstallerze. Protokół Appwrite Realtime (JSON):

  URL:  wss://<host>/v1/realtime?project=<id>&channels[]=tablesdb.<db>.tables.<tabela>.rows
  <- {"type":"connected","data":{"channels":[...],"user":{...}}}
  -> {"type":"authentication","data":{"session":"<secret sesji>"}}
  <- {"type":"response","data":{"to":"authentication","success":true,...}}   (starsze: {"type":"authenticated"})
  <- {"type":"event","data":{"events":["tablesdb.<db>.tables.<t>.rows.<id>.update",...],
                             "channels":[...],"timestamp":"...","payload":{wiersz}}}
  -> {"type":"ping"}                                                         (co 20 s)
  <- {"type":"error","data":{"code":1008,"message":"..."}}

Uwaga: tak jak sprawdza to appwrite_probe_v5.py, uwierzytelnienie sesją
idzie JAWNĄ wiadomością „authentication” PO połączeniu (nagłówek Cookie nie
jest używany), a sekret sesji pochodzi z nagłówka X-Fallback-Cookies /
ciasteczka a_session_<projekt> odpowiedzi logowania.

CO SIĘ DZIEJE BEZ REALTIME
--------------------------
Moduł jest „dzwonkiem”: mówi appwrite_client.py, że coś się zmieniło, a dane
i tak są pobierane/zapisywane tymi samymi, sprawdzonymi zapytaniami REST.
Jeśli Realtime jest niedostępny (proxy, brak internetu) - `connected` zostaje
False i klient NIE wraca do odpytywania REST - czeka na ponowne połączenie,
o które ta klasa sama się stara co stały, krótki odstęp
(`RECONNECT_INTERVAL_S`).
"""

import base64
import hashlib
import json
import os
import select
import socket
import ssl
import struct
import threading
import time
import urllib.parse

try:
    import debug_log
except Exception:  # pragma: no cover - moduł działa też samodzielnie (testy)
    debug_log = None

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JellyfishPC/1.0"

PING_INTERVAL_S = 20          # początkowy (tyle używa oficjalny SDK Appwrite)
PING_MAX_S = 50               # nigdy rzadziej niż co tyle
ADAPT_EVERY_S = 600           # po tylu sekundach STABILNEGO połączenia wydłużamy odstęp...
ADAPT_STEP_S = 5              # ...o tyle (ping/pong to ~27% całego ruchu aplikacji)
PONG_TIMEOUT_S = 25
CONNECT_TIMEOUT_S = 15
AUTH_TIMEOUT_S = 10
# Jeśli po wysłaniu „authentication” nie przyjdzie ani potwierdzenie, ani
# błąd - po tylu sekundach uznajemy połączenie za aktywne (różne wersje
# serwera odpowiadają różnie).
AUTH_GRACE_S = 5
SESSION_CHECK_INTERVAL_S = 30
RECONNECT_INTERVAL_S = 3


class WebSocketError(Exception):
    pass


class RealtimeError(Exception):
    pass


# ---------------------------------------------------------------------------
# Minimalny klient WebSocket
# ---------------------------------------------------------------------------

class WebSocket:
    def __init__(self, url: str, timeout: float = 10, ssl_context=None, origin=None):
        self.url = url
        self.origin = origin
        self.timeout = timeout
        self._ssl_context = ssl_context
        self._sock = None
        self._buf = bytearray()
        self._send_lock = threading.Lock()
        self._frag_opcode = None
        self._frag_data = bytearray()

    def connect(self):
        u = urllib.parse.urlsplit(self.url)
        secure = u.scheme == "wss"
        host = u.hostname
        port = u.port or (443 if secure else 80)
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        sock = socket.create_connection((host, port), timeout=self.timeout)
        try:
            if secure:
                ctx = self._ssl_context or ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            host_hdr = host if port in (80, 443) else f"{host}:{port}"
            request = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host_hdr}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                + (f"Origin: {self.origin}\r\n" if self.origin else "")
                + f"User-Agent: {_USER_AGENT}\r\n\r\n"
            )
            sock.sendall(request.encode("ascii"))

            data = b""
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    raise WebSocketError("serwer zamknął połączenie w trakcie handshake")
                data += chunk
                if len(data) > 65536:
                    raise WebSocketError("zbyt długa odpowiedź handshake")
            head, _, rest = data.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            parts = lines[0].split(" ", 2)
            code = parts[1] if len(parts) > 1 else "?"
            if code != "101":
                raise WebSocketError(f"handshake odrzucony: HTTP {code}")
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            expected = base64.b64encode(
                hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode()
            if headers.get("sec-websocket-accept") != expected:
                raise WebSocketError("nieprawidłowy Sec-WebSocket-Accept")
            self._buf.extend(rest)
            sock.settimeout(self.timeout)
            self._sock = sock
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            raise

    # -- wysyłanie ---------------------------------------------------------

    def _send_frame(self, opcode: int, payload: bytes = b""):
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self._send_lock:
            self._sock.sendall(bytes(header) + mask + masked)

    def send_text(self, text: str):
        self._send_frame(0x1, text.encode("utf-8"))

    # -- odbieranie --------------------------------------------------------

    def _readable(self, timeout: float) -> bool:
        if isinstance(self._sock, ssl.SSLSocket) and self._sock.pending():
            return True
        r, _, _ = select.select([self._sock], [], [], max(0.0, timeout))
        return bool(r)

    def _parse_one(self):
        """Zwraca kompletną wiadomość tekstową z bufora albo None, gdy w
        buforze nie ma jeszcze pełnej ramki. Ramki kontrolne (ping/pong/
        close) obsługuje po drodze."""
        while True:
            buf = self._buf
            if len(buf) < 2:
                return None
            b0, b1 = buf[0], buf[1]
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            n = b1 & 0x7F
            pos = 2
            if n == 126:
                if len(buf) < 4:
                    return None
                n = struct.unpack(">H", bytes(buf[2:4]))[0]
                pos = 4
            elif n == 127:
                if len(buf) < 10:
                    return None
                n = struct.unpack(">Q", bytes(buf[2:10]))[0]
                pos = 10
            if n > 32 * 1024 * 1024:
                raise WebSocketError("ramka zbyt duża")
            mask = b""
            if masked:
                if len(buf) < pos + 4:
                    return None
                mask = bytes(buf[pos:pos + 4])
                pos += 4
            if len(buf) < pos + n:
                return None
            payload = bytes(buf[pos:pos + n])
            del buf[:pos + n]
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))

            if opcode == 0x8:      # close
                try:
                    self._send_frame(0x8, payload[:2])
                except Exception:
                    pass
                raise WebSocketError("serwer zamknął połączenie (close)")
            if opcode == 0x9:      # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:      # pong
                continue
            if opcode in (0x0, 0x1, 0x2):
                if opcode != 0x0:
                    self._frag_opcode = opcode
                    self._frag_data = bytearray(payload)
                else:
                    self._frag_data.extend(payload)
                if fin:
                    data = bytes(self._frag_data)
                    op = self._frag_opcode
                    self._frag_data = bytearray()
                    self._frag_opcode = None
                    if op == 0x1:
                        return data.decode("utf-8", "replace")
                continue

    def recv(self, timeout: float = 1.0):
        """Tekst wiadomości albo None, gdy przez `timeout` s nic nie przyszło.
        Rzuca WebSocketError, gdy połączenie się zamknęło."""
        deadline = time.time() + timeout
        while True:
            msg = self._parse_one()
            if msg is not None:
                return msg
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            if not self._readable(remaining):
                return None
            try:
                chunk = self._sock.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError):
                continue
            if not chunk:
                raise WebSocketError("połączenie zamknięte przez serwer")
            self._buf.extend(chunk)

    def close(self):
        sock, self._sock = self._sock, None
        if sock is None:
            return
        try:
            header = bytes([0x88, 0x80]) + os.urandom(4)   # close, pusty payload, maska
            sock.sendall(header)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Klient Realtime (Appwrite)
# ---------------------------------------------------------------------------

_ACTION_TO_TYPE = {"create": "INSERT", "update": "UPDATE", "upsert": "UPDATE", "delete": "DELETE"}


def parse_event(data: dict, database_id: str):
    """Z ładunku „event” wyciąga (tabela, typ, wiersz) albo None.
    Nazwa zdarzenia: tablesdb.<db>.tables.<tabela>.rows.<id>.<akcja>."""
    payload = data.get("payload") or {}
    for ev in data.get("events") or []:
        parts = str(ev).split(".")
        # tablesdb . DB . tables . TABELA . rows . ID . akcja
        if len(parts) >= 7 and parts[0] == "tablesdb" and parts[2] == "tables" and parts[4] == "rows":
            if database_id and parts[1] != database_id:
                continue
            return parts[3], _ACTION_TO_TYPE.get(parts[-1], "UPDATE"), payload
    return None


class RealtimeListener:
    """Utrzymuje połączenie Realtime w tle.

    get_config()  -> dict z project_url (endpoint) / project_id / database_id /
                     session_secret (świeży; patrz appwrite_client._ensure_session)
    tables        -> ["children", "fun_facts_sync", ...]
    on_change(table, type, record, old_record) - wołane z wątku Realtime,
                   ma być szybkie (np. ustawić flagę/Event). `old_record` jest
                   zawsze {} (Appwrite nie przesyła poprzedniej wersji wiersza).
    on_status(connected: bool, reason: str)
    """

    def __init__(self, get_config, tables, on_change, on_status=None, ssl_context=None):
        self._get_config = get_config
        self._tables = list(tables)
        self._on_change = on_change
        self._on_status = on_status
        self._ssl_context = ssl_context
        self._stop = threading.Event()
        self._thread = None
        self.connected = False
        self.last_error = ""
        self._last_logged = None
        # Samodostrajanie odstępu między pingami: im rzadziej, tym mniej danych,
        # ale zbyt rzadko rozłączają pośredniki (NAT/proxy z krótkim limitem
        # bezczynności). Wydłużamy ostrożnie przy stabilnym połączeniu, a po
        # nieoczekiwanym zerwaniu cofamy się i zapamiętujemy sufit.
        self.ping_interval = PING_INTERVAL_S
        self._ceiling = PING_MAX_S
        self._up_since = 0.0

    # -- sterowanie --------------------------------------------------------

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="AppwriteRealtime")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._set_connected(False, "stopped")

    # -- wewnętrzne --------------------------------------------------------

    def _log(self, text: str):
        if text == self._last_logged:
            return
        self._last_logged = text
        if debug_log is not None:
            try:
                debug_log.log("appwrite_realtime", detail=text)
            except Exception:
                pass

    def _set_connected(self, value: bool, reason: str = ""):
        changed = value != self.connected
        self.connected = value
        if value and changed:
            self._up_since = time.time()
        if not value and changed and reason and reason != "stopped" and self._up_since:
            # zerwanie po dłuższym działaniu = ten odstęp był za rzadki -> cofnij i ustaw sufit
            if time.time() - self._up_since > 30 and self.ping_interval > PING_INTERVAL_S:
                self._ceiling = max(PING_INTERVAL_S, self.ping_interval - ADAPT_STEP_S)
                self.ping_interval = max(PING_INTERVAL_S, self.ping_interval - 2 * ADAPT_STEP_S)
            self._up_since = 0.0
        if not value and reason and reason != "stopped":
            self.last_error = reason
        if changed and self._on_status is not None:
            try:
                self._on_status(value, reason)
            except Exception:
                pass

    def _run(self):
        while not self._stop.is_set():
            err = ""
            try:
                self._session()
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            self._set_connected(False, err)
            if self._stop.is_set():
                break
            if err:
                self._log(f"Realtime niedostępny, próbuję ponownie za {RECONNECT_INTERVAL_S}s: {err}")
            self._stop.wait(RECONNECT_INTERVAL_S)

    def _ws_url(self, cfg: dict) -> str:
        endpoint = (cfg.get("project_url") or "").rstrip("/")
        pid = cfg.get("project_id") or ""
        db = cfg.get("database_id") or ""
        if not endpoint or not pid or not db:
            raise RuntimeError("brak project_url / project_id / database_id")
        import appwrite_http as _http
        if not _http.is_secure_endpoint(endpoint):
            # Przez ws:// sekret sesji szedłby plaintextem.
            raise RuntimeError("niezabezpieczony adres Realtime (wymagane https)")
        base = endpoint.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        channels = "".join(
            f"&channels%5B%5D=tablesdb.{db}.tables.{t}.rows" for t in self._tables)
        return f"{base}/realtime?project={urllib.parse.quote(pid)}{channels}"

    def _session(self):
        cfg = self._get_config() or {}
        secret = cfg.get("session_secret") or ""
        if not secret:
            raise RuntimeError("brak sesji (session_secret)")
        ws = WebSocket(self._ws_url(cfg), timeout=10, ssl_context=self._ssl_context,
                       origin=os.environ.get("JELLYFISHPC_APPWRITE_ORIGIN") or None)
        ws.connect()
        try:
            self._loop(ws, secret, cfg.get("database_id") or "")
        finally:
            ws.close()

    def _loop(self, ws, secret: str, database_id: str):
        started = time.time()
        connected_msg = False
        auth_sent_at = None
        authed = False
        last_ping = time.time()
        ping_sent_at = None
        saw_pong = False
        last_check = time.time()
        used_secret = secret

        while not self._stop.is_set():
            raw = ws.recv(timeout=1.0)
            now = time.time()

            if raw is not None:
                try:
                    msg = json.loads(raw)
                except Exception:
                    msg = None
                if isinstance(msg, dict):
                    typ = msg.get("type")
                    data = msg.get("data") or {}
                    if typ == "connected":
                        connected_msg = True
                        ws.send_text(json.dumps({"type": "authentication",
                                                 "data": {"session": secret}}))
                        auth_sent_at = now
                    elif typ == "authenticated":
                        authed = True
                    elif typ == "response":
                        if data.get("to") == "authentication":
                            if data.get("success", True):
                                authed = True
                            else:
                                raise RuntimeError(f"uwierzytelnienie odrzucone: {data.get('message')}")
                    elif typ == "pong":
                        saw_pong = True
                        ping_sent_at = None
                    elif typ == "error":
                        raise RuntimeError(f"błąd serwera Realtime: {data.get('message') or data}")
                    elif typ == "event":
                        parsed = parse_event(data, database_id)
                        if parsed:
                            table, etype, record = parsed
                            try:
                                self._on_change(table, etype, record or {}, {})
                            except Exception as e:
                                self._log(f"on_change: {type(e).__name__}: {e}")

            if not connected_msg:
                if now - started > CONNECT_TIMEOUT_S:
                    raise RuntimeError("przekroczono czas oczekiwania na komunikat „connected”")
                continue

            if not self.connected:
                if authed:
                    self._set_connected(True)
                elif auth_sent_at is not None and now - auth_sent_at >= AUTH_GRACE_S:
                    self._set_connected(True)
                elif auth_sent_at is not None and now - auth_sent_at > AUTH_TIMEOUT_S + 5:
                    raise RuntimeError("brak potwierdzenia uwierzytelnienia")

            # ping - podtrzymuje połączenie i wykrywa „martwe” (np. po uśpieniu laptopa).
            # Brak odpowiedzi egzekwujemy tylko, jeśli serwer kiedykolwiek odpowiedział pongiem.
            if ping_sent_at is not None and saw_pong and now - ping_sent_at > PONG_TIMEOUT_S:
                raise RuntimeError("brak odpowiedzi na ping")
            if self._up_since and now - self._up_since >= ADAPT_EVERY_S and self.ping_interval < self._ceiling:
                self.ping_interval = min(self._ceiling, self.ping_interval + ADAPT_STEP_S)
                self._up_since = now
            if ping_sent_at is None and now - last_ping >= self.ping_interval:
                ws.send_text(json.dumps({"type": "ping"}))
                last_ping = now
                ping_sent_at = now
                if not saw_pong:
                    ping_sent_at = None      # serwer nie odpowiada pongiem - nie czekamy na niego

            # sesja wymieniona w configu (ponowne logowanie) -> nowe połączenie
            if now - last_check >= SESSION_CHECK_INTERVAL_S:
                last_check = now
                fresh = (self._get_config() or {}).get("session_secret") or ""
                if fresh and fresh != used_secret:
                    raise RuntimeError("sesja została odnowiona - łączę ponownie")
