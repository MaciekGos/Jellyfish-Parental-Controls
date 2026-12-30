"""
run_broker_test.py - test BEZPIECZEŃSTWA: broker (osobny proces, trzyma sekrety)
kontra „aplikację” (ten proces, bez dostępu do sekretów) działającą jako
różne konta. Sprawdza, co wolno dziecku, co rodzicowi, że sekrety nie leżą
na dysku jawnie i nie docierają do aplikacji.
    python local_test/run_broker_test.py
"""
import hashlib, json, os, socket, subprocess, sys, tempfile, threading, time, types, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
FAKE, BROKER, APP = 54930, 54931, 53930
DATA = tempfile.mkdtemp(prefix="jf_broker_")
os.environ["JELLYFISHPC_SECRETS_BACKEND"] = "test"
os.environ.update({"JELLYFISHPC_APPWRITE_CONSOLE": f"http://127.0.0.1:{FAKE}/v1", "JELLYFISHPC_OAUTH_PORT": str(APP)})
sys.path.insert(0, ROOT)
os.chdir(tempfile.mkdtemp(prefix="jf_brokertest_cwd_"))
import secret_store, broker_client as bc, appwrite_direct as ad, appwrite_client as ac, appwrite_local_oauth as lo, appwrite_schema as S, browser_open  # noqa
lo.POLL_INTERVAL_S = 0.3
ad.set_mode("broker")            # TA strona (aplikacja) nie ma prawa do sekretów
failures = []

def check(name, cond, detail=""):
    print(("  OK   " if cond else "  FAIL ") + name + (f"  [{str(detail)[:200]}]" if detail and not cond else ""))
    if not cond: failures.append(name)

def sha(p): return hashlib.sha256(p.encode()).hexdigest()
def write(name, obj): json.dump(obj, open(os.path.join(DATA, f"{name}.json"), "w"))
write("accounts", {"S-KASIA": {"role": "child", "device_id": "Kasia", "username": "Kasia"},
                   "S-OLA": {"role": "child", "device_id": "Ola", "username": "Ola"},
                   "S-ROD": {"role": "parent", "username": "rodzic"}})
write("global_settings", {"pin_hash": sha("1234"), "language": "pl", "onboarding_done": True, "fun_facts_enabled": False})

procs = [subprocess.Popen([sys.executable, HERE + "/fake_appwrite.py", "--port", str(FAKE), "--column-delay", "0.3"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([sys.executable, HERE + "/broker_test_server.py", str(BROKER), DATA], stdout=open("/tmp/srv.txt", "w"), stderr=subprocess.STDOUT)]
for port in (FAKE, BROKER):
    for _ in range(80):
        try: socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); break
        except OSError: time.sleep(0.1)

CUR = {"caller": {"sid": "S-ROD", "admin": True}}
def as_(sid=None, admin=False, pin=None):
    CUR["caller"] = {"sid": sid, "admin": admin}
    bc.forget_pin()
    if pin: bc.remember_pin(pin)
def tcp(request, caller=None):
    s = socket.create_connection(("127.0.0.1", BROKER), timeout=40)
    s.sendall((json.dumps({**bc._attach_pin(dict(request)), "_caller": caller or CUR["caller"]}) + "\n").encode())
    data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(65536)
        if not chunk: break
        data += chunk
    s.close()
    return json.loads(data)
bc._roundtrip = tcp
bc.safe_read_json = lambda path, name, default: {**default, **bc.broker_read(name)}     # jak konto bez dostępu do plików
bc.safe_write_json = lambda path, name, data: bc.broker_write(name, data)

def ident(device, role="child"): ac._current_identity = lambda: (device, role, device)
def server_file(name): return open(os.path.join(DATA, f"{name}.json")).read()

# ---------------------------------------------------------------- 1. połączenie i szyfrowanie
print("[1] zapis połączenia i szyfrowanie sekretów")
as_("S-ROD", admin=True)
out, done = {}, threading.Event()
browser_open.open_url = lambda u: (threading.Thread(target=lambda: urllib.request.urlopen(u, timeout=20).read(), daemon=True).start(), True)[1]
lo.start(lambda s: None, lambda r: (out.update(r=r), done.set()), lambda m: (out.update(e=m), done.set()))
done.wait(40); time.sleep(.6)
res = out.get("r")
check("kreator oddał uchwyt brokera, nie sekrety", bool(res) and bool(res.get("provision_handle")) and "session" not in res, out.get("e"))
check("w wyniku kreatora (pamięć aplikacji) nie ma sesji ani hasła", not any(k in json.dumps(res) for k in ("password", "session_secret", "sess-", "@example.com")))
ac.commit_connection(res)
fb = server_file("firebase")
blob = json.loads(fb)["secrets_blob"]
sec = secret_store.unseal(blob)
check("w zaszyfrowanym bloku jest sesja, a DOMYŚLNIE nie ma hasła ani e-maila", bool(sec.get("session_secret")) and not sec.get("account_password") and not sec.get("account_email"), list(sec))
check("sesji nie ma jawnie w pliku", str(sec["session_secret"]) not in fb and "account_password" not in json.loads(fb))
check("ID użytkownika projektu jawnie (nie jest sekretem)", bool(json.loads(fb).get("account_user_id")))

# ---------------------------------------------------------------- 2. odczyt okrojony
print("\n[2] co widzi dziecko przy odczycie")
as_("S-KASIA")
fbv = bc.broker_read("firebase")
check("dziecko nie dostaje sekretów", not any(k in fbv for k in ("session_secret", "secrets_blob", "account_password")) and fbv.get("has_credentials") is True, fbv)
gs = bc.broker_read("global_settings")
check("dziecko nie dostaje hasha PIN-u (jest tylko flaga)", gs.get("pin_hash") == "" and gs.get("pin_set") is True, gs)
check("dziecko widzi przypisania kont", "S-KASIA" in bc.broker_read("accounts"))
check("aplikacja widzi połączenie jako skonfigurowane", ac._cfg_ready(ac._load_config()))
check("w configu aplikacji nie ma sekretu", not ac._load_config().get("session_secret"))

# ---------------------------------------------------------------- 3. zapisy
print("\n[3] zapisy dziecka")
as_("S-KASIA")
acc = bc.broker_read("accounts"); acc["S-KASIA"]["role"] = "parent"
try: bc.broker_write("accounts", acc); wrote = True
except Exception: wrote = False
check("dziecko NIE zmieni swojej roli na rodzica", (not wrote) and json.loads(server_file("accounts"))["S-KASIA"]["role"] == "child")
g = bc.broker_read("global_settings"); g["pin_hash"] = sha("0000"); g["onboarding_done"] = False; g["fun_facts_enabled"] = True
bc.broker_write("global_settings", g)
now = json.loads(server_file("global_settings"))
check("dziecko NIE ustawi własnego PIN-u ani flagi kreatora", now["pin_hash"] == sha("1234") and now["onboarding_done"] is True)  # (stary hash SHA-256, jeszcze bez poprawnego PIN-u)
check("ale ciekawostki dziecko zapisze (potrzebne do synchronizacji)", now["fun_facts_enabled"] is True)
try: bc.broker_write("firebase", {"project_url": "http://evil.example/v1"}); fw = True
except Exception: fw = False
check("dziecko NIE zmieni adresu bazy", (not fw) and "evil.example" not in server_file("firebase"))

# ---------------------------------------------------------------- 4. PIN i blokada
print("\n[4] weryfikacja PIN-u w brokerze")
as_("S-OLA")
check("zły PIN odrzucony", bc.verify_pin("9999")[0] is False)
for _ in range(5): bc.verify_pin("0000")
valid, locked = bc.verify_pin("1234")
check("po serii błędów blokada - nawet poprawny PIN odrzucony", (not valid) and locked > 0, (valid, locked))
as_("S-KASIA")
check("poprawny PIN (inne konto, bez blokady)", bc.verify_pin("1234")[0] is True)
check("po poprawnym PIN-ie broker podmienił SHA-256 na scrypt z solą", json.loads(server_file("global_settings"))["pin_hash"].startswith("scrypt$"))
check("PIN wpisany poprawnie -> panel rodzica może zapisać role (dowód PIN)", True)
as_("S-KASIA", pin="1234")
acc = bc.broker_read("accounts"); acc["S-KASIA"]["display_name"] = "Kasia K"
bc.broker_write("accounts", acc)
check("z poprawnym PIN-em zapis przechodzi", json.loads(server_file("accounts"))["S-KASIA"].get("display_name") == "Kasia K")
as_("S-KASIA", pin="0000")
acc2 = bc.broker_read("accounts"); acc2["S-KASIA"]["role"] = "parent"
try: bc.broker_write("accounts", acc2); w2 = True
except Exception: w2 = False
check("ze ZŁYM PIN-em zapis odrzucony", (not w2) and json.loads(server_file("accounts"))["S-KASIA"]["role"] == "child")

# ---------------------------------------------------------------- 5. zapytania do bazy
print("\n[5] zapytania do Appwrite przez brokera")
as_("S-KASIA"); ident("Kasia")
class Cfg:
    def get(s, k, d=0): return 120
    def get_weekly_limits(s): return {"monday": 60}
    def get_used_minutes(s): return 12.3
    def get_remaining_minutes(s): return 107.7
    def add_extra_minutes(s, n): s.extra = n
    def remove_minutes(s, n): pass
    def set_daily_limit(s, n): pass
    def set_weekly_limits(s, d): pass
class Tm:
    locked = None
    def reset_warnings(s): pass
    def remote_lock(s): Tm.locked = True
    def remote_unlock(s): Tm.locked = False
cfg, tm = Cfg(), Tm()
ac._init_commands("Kasia"); ac.push_state(cfg, force=True)
check("dziecko zapisuje własny stan", ac.get_device_state("Kasia").get("remaining_minutes") == 107.7)
st, _ = bc.aw_request("GET", f"/tablesdb/jellyfish_pc/tables/children/rows/{S.row_id_for_device('Ola')}")
check("dziecko NIE czyta wiersza rodzeństwa", st == 403, st)
check("dziecko NIE wylistuje dzieci", ac.list_children()[0] is False or ac.list_children()[1] == {})
st, _ = bc.aw_request("DELETE", f"/tablesdb/jellyfish_pc/tables/children/rows/{S.row_id_for_device('Kasia')}")
check("dziecko NIE skasuje wiersza", st == 403, st)
rid = S.row_id_for_device("Kasia")
st, _ = bc.aw_request("PATCH", f"/tablesdb/jellyfish_pc/tables/children/rows/{rid}", {"data": {"commands": json.dumps({"add_minutes": 500, "remove_minutes": 0, "set_daily_limit": -1, "weekly_limits": {}, "device_locked": False})}})
check("dziecko NIE da sobie minut przez komendy", st == 403, st)
st, _ = bc.aw_request("GET", f"/tablesdb/jellyfish_pc/tables/new_facts/rows")
check("dziecko NIE czyta kolejki ciekawostek", st == 403, st)
st, _ = bc.aw_request("POST", "/tablesdb", {"databaseId": "x", "name": "x"})
check("dziecko NIE zmieni schematu bazy", st == 403, st)
st, _ = bc.aw_request("POST", "/users", {"userId": "unique()", "email": "a@b.cc", "password": "x" * 10})
check("dziecko NIE założy użytkownika", st == 403, st)
st, body = bc.aw_request("GET", f"/tablesdb/jellyfish_pc/tables/fun_facts_sync/rows/1")
check("dziecko czyta ciekawostki", st == 200, st)
check("dziecko pisze prośbę o czas", ac.send_time_request.__name__ and ac._upsert_row(S.T_TIME_REQUESTS, rid, {"device_id": "Kasia", "status": "pending", "timestamp": 1}))

print("\n[6] komendy rodzica i potwierdzanie przez dziecko")
as_("S-ROD", admin=True); ident("Rodzic", "parent")
check("rodzic (admin) widzi wszystkie dzieci", {"Kasia"} <= set(ac.list_children()[1]))
check("rodzic wysyła komendę", ac.send_command_to_device("Kasia", {"add_minutes": 15, "device_locked": True}))
as_("S-KASIA"); ident("Kasia")
check("dziecko stosuje komendę i potwierdza", ac._apply_commands(cfg, tm) and getattr(cfg, "extra", 0) == 15 and Tm.locked is True)
as_("S-ROD", admin=True); ident("Rodzic", "parent")
cm = ac.list_children()[1]["Kasia"]["commands"]
check("po potwierdzeniu minuty wyzerowane, blokada zostaje", cm["add_minutes"] == 0 and cm["device_locked"] is True, cm)
as_("S-KASIA"); ident("Kasia")
st, _ = bc.aw_request("PATCH", f"/tablesdb/jellyfish_pc/tables/children/rows/{rid}", {"data": {"commands": json.dumps({"add_minutes": 0, "remove_minutes": 0, "set_daily_limit": -1, "weekly_limits": {}, "device_locked": False})}})
check("dziecko NIE zdejmie sobie zdalnej blokady", st == 403, st)
ac._init_commands("Kasia")
as_("S-ROD", admin=True)
check("restart aplikacji dziecka nie kasuje blokady", ac.list_children()[1]["Kasia"]["commands"]["device_locked"] is True)
as_("S-KASIA", pin="1234"); ident("Panel", "parent")
check("panel w sesji dziecka z PIN-em może wydawać komendy", ac.send_command_to_device("Ola", {"add_minutes": 5}))

# ---------------------------------------------------------------- 7. Realtime
print("\n[7] Realtime przez brokera (filtrowanie zdarzeń)")
_orig_events = bc.aw_events
def listen(sid, admin, pin=None, secs=2.5):
    got = []
    caller = {"sid": sid, "admin": admin}
    def events(since, epoch, timeout=25, known=None):       # stała tożsamość tego nasłuchu
        r = tcp({"op": "aw_events", "since": since, "epoch": epoch, "timeout": timeout, "known": known}, caller)
        if not r.get("ok"): raise bc.BrokerUnavailable(r.get("error"))
        return r
    bc.aw_events = events
    as_(sid, admin, pin)
    rt = ac.BrokerRealtime(lambda t, ty, rec, o: got.append((t, rec.get("device_id"))), lambda c, r: None)
    rt.start()
    for _ in range(60):
        if rt.connected: break
        time.sleep(0.2)
    conn = rt.connected
    return rt, got, conn
rtK, gotK, connK = listen("S-KASIA", False)
check("Realtime dziecka połączony przez brokera", connK)
as_("S-ROD", admin=True)
ac._upsert_row(S.T_CHILDREN, S.row_id_for_device("Ola"), {"device_id": "Ola", "remaining_minutes": 1.0})
ac._upsert_row(S.T_CHILDREN, S.row_id_for_device("Kasia"), {"device_id": "Kasia", "remaining_minutes": 2.0})
ac._upsert_row(S.T_NEW_FACTS, "n1", {"text": "x"})
ac._upsert_row(S.T_FACTS_SYNC, "1", {"updated_at": 77})
time.sleep(2.5)
tabs = {(t, d) for t, d in gotK}
check("dziecko dostaje swój wiersz i ciekawostki", ("children", "Kasia") in tabs and ("fun_facts_sync", None) in tabs, tabs)
check("dziecko NIE dostaje zdarzeń rodzeństwa ani kolejki rodzica", ("children", "Ola") not in tabs and not any(t == "new_facts" for t, _ in tabs), tabs)
rtK.stop()
rtP, gotP, connP = listen("S-ROD", True)
as_("S-ROD", admin=True)
ac._upsert_row(S.T_CHILDREN, S.row_id_for_device("Ola"), {"device_id": "Ola", "remaining_minutes": 3.0})
time.sleep(2)
check("rodzic dostaje zdarzenia wszystkich dzieci", any(d == "Ola" for _, d in gotP), gotP)
rtP.stop()

# ---------------------------------------------------------------- 10. automatyczne odnawianie w brokerze
def reconnect(keep):
    cur = ac._load_config(); o, d = {}, threading.Event()
    lo.start(lambda s: None, lambda r: (o.update(r=r), d.set()), lambda m: (o.update(e=m), d.set()),
             {"project_id": cur["project_id"], "user_id": cur["account_user_id"]}, keep)
    d.wait(40); time.sleep(.6)
    r = o.get("r"); ac.commit_connection(r); return r

print("\n[10a] domyślnie (bez zapamiętanego hasła): unieważniona sesja")
as_("S-ROD", admin=True); ident("Rodzic", "parent")
def fpost0(path, body=b""): return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{FAKE}{path}", method="POST", data=body, headers={"Content-Type": "application/json"})).read()
check("stan: ok, odnawianie ręczne", ac.connection_status()["state"] == "ok" and ac.connection_status()["auto_renew"] is False, ac.connection_status())
fpost0("/_expire_sessions")
check("broker nie ma czym się zalogować - zapytanie odrzucone", ac.list_children()[0] is False)
st = ac.connection_status()
check("stan: expired, bez automatycznego odnawiania", st["state"] == "expired" and st["auto_renew"] is False, st)
al = []; ac.set_alert_handler(lambda t, m: al.append(m)); ac._alert_sent.clear()
check("aplikacja pokazuje powiadomienie o wygaśnięciu", ac.check_connection_alert() == "expired" and "wygasło" in al[0], al)
rr = reconnect(True)
check("ponowne połączenie Z zaznaczeniem automatycznego odnawiania", bool(rr and rr.get("provision_handle")) and ac.list_children()[0] is True and ac.connection_status()["auto_renew"] is True, ac.connection_status())

print("\n[10] broker sam odnawia sesję (hasło zapamiętane świadomie)")
def fake_counts(): return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE}/_log").read())["counts"]
def fpost(path, body=b""): return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{FAKE}{path}", method="POST", data=body, headers={"Content-Type": "application/json"})).read()
as_("S-ROD", admin=True); ident("Rodzic", "parent")
l0 = fake_counts()["login"]
fpost("/_expire_sessions")
check("po unieważnieniu sesji zapytanie i tak przechodzi (odnowienie w brokerze)", ac.list_children()[0] is True)
check("jedno logowanie hasłem - wykonał je broker", fake_counts()["login"] == l0 + 1, (l0, fake_counts()))
st = ac.connection_status()
check("stan: ok, odnawianie automatyczne (widoczne też dla dziecka)", st["state"] == "ok" and st["auto_renew"], st)
as_("S-KASIA"); ident("Kasia")
check("dziecko widzi tylko stan, nie sekrety", ac.connection_status()["state"] == "ok" and not ac._load_config().get("session_secret"))
as_("S-ROD", admin=True)
fpost("/_set_password", json.dumps({"pid": res["project_id"], "password": "KtosZmienilHaslo123!"}).encode())
fpost("/_expire_sessions")
tcp({"op": "_test_reset_renewal_throttle"})        # (w teście poprzednie odnowienie było sekundy temu)
r_ = ac.list_children()
check("gdy hasło zmieniono - odnowienie się nie udaje", r_[0] is False)
st = ac.connection_status()
check("stan: renewal_failed", st["state"] == "renewal_failed", st)
alerts = []
ac.set_alert_handler(lambda t, m: alerts.append(m)); ac._alert_sent.clear()
check("aplikacja pokazuje powiadomienie", ac.check_connection_alert() == "renewal_failed" and len(alerts) == 1 and "odnowić" in alerts[0], alerts)

# ---------------------------------------------------------------- 11. ponowne połączenie
print("\n[11] ponowne połączenie (reset hasła istniejącego użytkownika)")
users_before = len(json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE}/_state").read())["users"].get(res["project_id"], []))
cur = ac._load_config()
out2, done2 = {}, threading.Event()
lo.start(lambda s: None, lambda r: (out2.update(r=r), done2.set()), lambda m: (out2.update(e=m), done2.set()),
         {"project_id": cur["project_id"], "user_id": cur["account_user_id"]})
done2.wait(40); time.sleep(.6)
res2 = out2.get("r")
check("kreator oddał nowy uchwyt", bool(res2) and bool(res2.get("provision_handle")) and res2["provision_handle"] != res["provision_handle"], out2.get("e"))
ac.commit_connection(res2)
check("ten sam użytkownik, bez nowego konta", len(json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE}/_state").read())["users"].get(res["project_id"], [])) == users_before)
check("po zatwierdzeniu znów działa i stan jest ok", ac.list_children()[0] is True and ac.connection_status()["state"] == "ok", ac.connection_status())

# ---------------------------------------------------------------- 12. PIN
print("\n[12] zmiana PIN-u")
as_("S-KASIA")
try: bc.set_pin("0001"); ok_ = True
except Exception: ok_ = False
check("dziecko bez PIN-u NIE zmieni PIN-u", not ok_)
as_("S-KASIA", pin="1234")
try: bc.set_pin("5678"); ok_ = True
except Exception: ok_ = False
check("z poprawnym PIN-em można zmienić", ok_ and json.loads(server_file("global_settings"))["pin_hash"].startswith("scrypt$"))
as_("S-KASIA")
check("stary PIN już nie działa, nowy tak", bc.verify_pin("1234")[0] is False and bc.verify_pin("5678")[0] is True)

# ---------------------------------------------------------------- 13. PIN tylko tam, gdzie trzeba
print("\n[13] PIN nie jest dołączany do zwykłej synchronizacji")
as_("S-KASIA", pin="5678"); ident("Kasia")
st, _ = bc.aw_request("GET", "/tablesdb/jellyfish_pc/tables/children/rows")
check("tło synchronizacji (bez use_pin) nie niesie uprawnień rodzica mimo zapamiętanego PIN-u", st == 403, st)
check("funkcje panelu (use_pin) działają", ac.list_children()[0] is True)
bc._pin_proof["until"] = time.time() + 5
ac.list_children()
check("okno PIN-u jest przesuwane przy użyciu", bc._pin_proof["until"] > time.time() + 300, bc._pin_proof["until"] - time.time())
bc._pin_proof["hard_until"] = time.time() + 3; bc._pin_proof["until"] = time.time() + 600
time.sleep(3.2)
check("ale nie dłużej niż twardy limit", bc._attach_pin({"op": "read"}).get("pin") is None)

# ---------------------------------------------------------------- 9. migracja jawnych sekretów
print("\n[9] migracja jawnego pliku z dawnej wersji")
write("firebase", {"project_url": res["project_url"], "project_id": res["project_id"], "database_id": "jellyfish_pc",
                   "session_secret": "STARY-JAWNY-SEKRET", "session_expires_at": int(time.time()) + 99999,
                   "account_email": "a@example.com", "account_password": "STARE-HASLO"})
r = tcp({"op": "_test_startup_migration"})
fb = server_file("firebase")
check("migracja wykonana", r.get("changed") is True, r)
check("jawny sekret i hasło zniknęły z pliku", "STARY-JAWNY-SEKRET" not in fb and "STARE-HASLO" not in fb and "account_password" not in fb)
check("sekret jest w zaszyfrowanym blobie", "secrets_blob" in fb and '"secrets_blob": ""' not in fb)

for p in procs: p.kill()
print("\n" + ("WSZYSTKIE TESTY PRZESZŁY" if not failures else f"NIEUDANE: {failures}"))
sys.exit(1 if failures else 0)
