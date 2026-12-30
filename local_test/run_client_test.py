"""
run_client_test.py - test appwrite_client.py + appwrite_realtime.py na atrapie
(fake_appwrite.py): sesja, CRUD wierszy, komendy, zmiana nazwy, odnawianie
sesji po 401, Realtime (zdarzenia po zapisie) i migracja.
    python local_test/run_client_test.py
"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
PORT, APP_PORT = 54998, 53998
os.environ.update({"JELLYFISHPC_APPWRITE_CONSOLE": f"http://127.0.0.1:{PORT}/v1",
                   "JELLYFISHPC_OAUTH_PORT": str(APP_PORT)})
sys.path.insert(0, ROOT)
os.chdir(tempfile.mkdtemp(prefix="jf_clienttest_"))
import browser_open, appwrite_local_oauth as lo, appwrite_client as ac, appwrite_direct as ad, appwrite_schema as S  # noqa
ad.set_mode('direct')
lo.POLL_INTERVAL_S = 0.3
failures = []

def check(name, cond, detail=""):
    print(("  OK   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond: failures.append(name)

p = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_appwrite.py"), "--port", str(PORT), "--column-delay", "0.3"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_log", timeout=1).read(); break
    except Exception: time.sleep(0.1)

def connect(keep=True):
    out, done = {}, threading.Event()
    browser_open.open_url = lambda u: (threading.Thread(target=lambda: urllib.request.urlopen(u, timeout=20).read(), daemon=True).start(), True)[1]
    lo.start(lambda s: None, lambda r: (out.update(r=r), done.set()), lambda m: (out.update(e=m), done.set()), None, keep)
    done.wait(40); time.sleep(0.6)
    return out.get("r"), out.get("e")

def config_from(res):
    s = res["session"]
    return {**ac.DEFAULT_CONFIG, "project_url": res["project_url"], "project_id": res["project_id"],
            "database_id": res["database_id"], "session_secret": s["session_secret"],
            "session_expires_at": s["session_expires_at"], "session_issued_at": s["session_issued_at"],
            "account_email": s["account_email"], "account_password": s["account_password"]}

res, err = connect()
check("połączenie kreatorem", bool(res), err)
STORE = {"cfg": config_from(res)}
ad.load_config = lambda: dict(STORE["cfg"])
ad.save_config = lambda c: STORE.update(cfg=dict(c))
IDENT = {"v": ("Kasia", "child", "Kasia K")}
ac._current_identity = lambda: IDENT["v"]

check("is_configured", ac.is_configured())

print("\n[wiersze i komendy]")
did = "Kasia"
check("brak wpisu na początku", not ac.check_device_exists("", did))
ac._init_commands(did)
check("wpis po _init_commands", ac.check_device_exists("", did))
check("send_command (add_minutes)", ac.send_command_to_device(did, {"add_minutes": 15}))
ok, kids = ac.list_children()
k = kids.get(did, {})
check("list_children: komendy jako dict", ok and k.get("commands", {}).get("add_minutes") == 15 and k["commands"]["set_daily_limit"] == -1, k)
check("device_id z polskimi znakami / spacją", ac.send_command_to_device("Zosia Żółć", {"add_minutes": 1}) and ac.check_device_exists("", "Zosia Żółć"))

class Cfg:
    def __init__(s): s.extra = 0; s.removed = 0; s.weekly = None
    def add_extra_minutes(s, n): s.extra += n
    def remove_minutes(s, n): s.removed += n
    def set_daily_limit(s, n): pass
    def set_weekly_limits(s, d): s.weekly = d
    def get(s, k, d=0): return 120
    def get_weekly_limits(s): return {"monday": 60}
    def get_used_minutes(s): return 12.34
    def get_remaining_minutes(s): return 107.66
class Tm:
    def __init__(s): s.locked = None
    def reset_warnings(s): pass
    def remote_lock(s): s.locked = True
    def remote_unlock(s): s.locked = False
cfg, tm = Cfg(), Tm()
check("push_state zapisuje stan (typy int/float)", (ac.push_state(cfg, force=True), ac.get_device_state(did)["remaining_minutes"] == 107.7)[1])
st = ac.get_device_state(did)
check("stan: limity tygodniowe i nazwa", st["weekly_limits"] == {"monday": 60} and st["display_name"] == "Kasia K", st)
ac.send_command_to_device(did, {"weekly_limits": {"friday": 90}, "device_locked": True})
check("_apply_commands stosuje komendy", ac._apply_commands(cfg, tm) and cfg.extra == 15 and cfg.weekly == {"friday": 90} and tm.locked is True)
cmds = ac.list_children()[1][did]["commands"]
check("po zastosowaniu add_minutes wyzerowane", cmds["add_minutes"] == 0 and cmds["weekly_limits"] == {})
check("set_display_name", ac.set_display_name(did, "Nowa") and ac.get_device_state(did)["display_name"] == "Nowa")
ac.send_command_to_device(did, {"add_minutes": 3})
check("rename_child kopiuje dane", ac.rename_child(did, "Basia") and ac.check_device_exists("", "Basia") and not ac.check_device_exists("", did))
b = ac.list_children()[1].get("Basia", {})
check("po zmianie nazwy zachowane limity, stan i komendy", b and b["remaining_minutes"] == 107.7 and b["weekly_limits"] == {"monday": 60} and b["commands"].get("add_minutes") == 3, b)
check("time request", ac.send_time_request.__name__ and (IDENT.update(v=("Basia", "child", "B")) or True) and ac.send_time_request()[0])
check("delete_device", ac.delete_device("Basia") and not ac.check_device_exists("", "Basia"))
many = [S.row_id_for_device(f"d{i}") for i in range(130)]
for i in range(130):
    ac._upsert_row(S.T_CHILDREN, many[i], {"device_id": f"d{i}"})
ok, kids = ac.list_children()
check("paginacja >100 wierszy", ok and len(kids) >= 130, len(kids))

print("\n[oszczędność danych]")
def conns(): return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_log").read())["counts"]["connections"]
c0 = conns()
for _ in range(25):
    ac.get_device_state("Zosia Żółć")
check("25 zapytań na jednym połączeniu (keep-alive)", conns() - c0 <= 2, conns() - c0)
check("kontrola zapasowa co 15 min", ac.REALTIME_SAFETY_POLL_S == 900)

print("\n[ciekawostki]")
import types
facts = types.ModuleType("fun_facts")
facts.get_settings = lambda: {"enabled": True, "default_enabled": True, "parent_facts": [{"text": "ąę"}], "updated_at": 50}
got = {}
facts.replace_all_facts = lambda e, d, f, u: got.update(f=f, u=u)
facts.add_parent_fact = lambda t, c="": got.setdefault("added", []).append(t)
facts.remove_parent_fact = lambda t, c="": got.setdefault("removed", []).append(t)
sys.modules["fun_facts"] = facts
IDENT["v"] = ("Rodzic", "parent", "Rodzic")
ac._sync_fun_facts()
row = ac._get_row(S.T_FACTS_SYNC, "1")[1]
check("rodzic wysyła ciekawostki (JSON jako tekst)", row["updated_at"] == 50 and json.loads(row["facts"]) == [{"text": "ąę"}], row)
ac._upsert_row(S.T_FACTS_SYNC, "1", {"facts": json.dumps(["z telefonu"]), "updated_at": 99})
ac._sync_fun_facts()
check("nowsza lista z telefonu zastępuje lokalną", got.get("f") == ["z telefonu"] and got.get("u") == 99, got)
ac._upsert_row(S.T_NEW_FACTS, "n1", {"text": "nowa", "action": "add", "child_id": "", "created_at": 1})
ac._upsert_row(S.T_NEW_FACTS, "n2", {"text": "stara", "action": "delete"})
check("_process_new_facts", ac._process_new_facts() and got["added"] == ["nowa"] and got["removed"] == ["stara"])
check("kolejka new_facts opróżniona", ac._list_rows(S.T_NEW_FACTS)[1] == [])

print("\n[sesja i automatyczne odnawianie]")
def logins(): return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_log").read())["counts"]["login"]
def post(path, body=b""): return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST", data=body, headers={"Content-Type": "application/json"})).read()
res_np, _e = connect(False)
check("domyślne połączenie (bez zaznaczenia) nie niesie hasła", bool(res_np) and not res_np["session"].get("account_password"))
check("stan połączenia: ok, odnawianie automatyczne (hasło zapamiętane świadomie)", ac.connection_status()["state"] == "ok" and ac.connection_status()["auto_renew"])
l0, old_secret = logins(), STORE["cfg"]["session_secret"]
post("/_expire_sessions")
IDENT["v"] = ("Kasia", "child", "Kasia K")
check("sesja unieważniona -> broker odnawia sam, zapytanie przechodzi", ac.send_command_to_device("Kasia", {"add_minutes": 5}))
check("nowa sesja zapisana, dokładnie jedno logowanie", STORE["cfg"]["session_secret"] != old_secret and logins() == l0 + 1, (l0, logins()))
# proaktywnie, zanim wygaśnie
STORE["cfg"]["session_issued_at"] = int(time.time()) - 360 * 86400
STORE["cfg"]["session_expires_at"] = int(time.time()) + 5 * 86400
old_secret = STORE["cfg"]["session_secret"]
ac.get_device_state("Kasia")
check("odnowienie z wyprzedzeniem (5 dni do końca)", STORE["cfg"]["session_secret"] != old_secret and STORE["cfg"]["session_expires_at"] > time.time() + 300 * 86400)
# hasło zmienione/użytkownik skasowany
post("/_set_password", json.dumps({"pid": res["project_id"], "password": "ZmienioneHaslo123!"}).encode())
post("/_expire_sessions")
ad._renew["last"] = 0          # (w teście poprzednie odnowienie było sekundy temu)
l1 = logins()
check("odnowienie nie może się udać -> zapytanie odrzucone", not ac.send_command_to_device("Kasia", {"add_minutes": 5}))
st_ = ac.connection_status()
check("stan: renewal_failed (komunikat dla użytkownika)", st_["state"] == "renewal_failed", st_)
ac.send_command_to_device("Kasia", {"add_minutes": 5}); ac.send_command_to_device("Kasia", {"add_minutes": 5})
check("po porażce nie zasypuje logowaniami (przerwa)", logins() == l1 + 1, (l1, logins()))
alerts = []
ac.set_alert_handler(lambda t, m: alerts.append((t, m)))
ac.is_configured = lambda: True
check("alert wysłany", ac.check_connection_alert() == "renewal_failed" and len(alerts) == 1, alerts)
ac.check_connection_alert()
check("alert nie powtarza się przez dobę", len(alerts) == 1)
# ponowne połączenie przywraca działanie
res_r, err_r = connect()
STORE["cfg"] = config_from(res_r)
ad.reset_renewal_state()
check("po ponownym połączeniu wszystko działa", ac.send_command_to_device("Kasia", {"add_minutes": 5}) and ac.connection_status()["state"] == "ok")
check("po powrocie do normy alerty są czyszczone", ac.check_connection_alert() is None and not ac._alert_sent)
# brak hasła (stara konfiguracja / tryb bez odnawiania)
c = dict(STORE["cfg"]); c["account_email"] = c["account_password"] = ""; c["session_expires_at"] = int(time.time()) + 5 * 86400
st2 = ad.connection_status(c)
check("bez hasła, 5 dni do końca: expiring", st2["state"] == "expiring" and st2["days_left"] in (4, 5) and not st2["auto_renew"], st2)
ad._auth_failed = False


print("\n[odporność na chwilowe awarie, sygnał życia, ping]")
import appwrite_http as _h
# 1) brak internetu przy odnawianiu (sesja wygasła) NIE jest „złym hasłem”
real_login_ex = _h.login_ex
STORE["cfg"]["session_expires_at"] = int(time.time()) - 10
ad._renew.update(fails=0, transient=0, last=0.0, retry_at=0.0)
_h.login_ex = lambda *a, **k: (False, "HTTP 0 network down", 0)
ok_ = ac.send_command_to_device("Kasia", {"add_minutes": 1})
st_ = ac.connection_status()
check("brak sieci przy odnawianiu: zapytanie odpada, ale stan to nie 'wygasło' ani 'renewal_failed'", (not ok_) and st_["state"] == "ok" and st_.get("retrying"), st_)
check("…i to nie jest liczone jako odrzucone hasło", ad._renew["fails"] == 0 and ad._renew["transient"] == 1)
_h.login_ex = real_login_ex
ad._renew["retry_at"] = 0.0; ad._renew["last"] = 0.0
check("po powrocie sieci odnowienie samo się udaje", ac.send_command_to_device("Kasia", {"add_minutes": 1}) and ac.connection_status()["state"] == "ok")
# 2) codzienny sygnał życia
STORE["cfg"]["last_keepalive_at"] = 0; ad._last_ok_at = 0.0
n0 = len([e for e in json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_log").read())["log"] if "fun_facts_request" in e["p"]])
check("sygnał życia wysłany i data zapisana", ad.keepalive() and STORE["cfg"]["last_keepalive_at"] > 0)
check("drugi raz tego samego dnia - nie wysyła", ad.keepalive() is False)
STORE["cfg"]["last_keepalive_at"] = 0; ad._last_ok_at = time.time()
check("gdy był normalny ruch - sygnał życia zbędny", ad.keepalive() is False)
# 3) samodostrajający się ping
import appwrite_realtime as art
art.PING_INTERVAL_S, art.ADAPT_EVERY_S, art.ADAPT_STEP_S, art.PING_MAX_S = 1, 1, 1, 3
rt2 = art.RealtimeListener(ac._ensure_session, ["children"], lambda *a: None, lambda c, r: None)
rt2.start()
for _ in range(80):
    if rt2.ping_interval >= 3: break
    time.sleep(0.2)
check("ping wydłuża się przy stabilnym połączeniu (do sufitu)", rt2.ping_interval == 3, rt2.ping_interval)
rt2.connected = True; rt2._up_since = time.time() - 100
rt2._set_connected(False, "boom")
check("po nieoczekiwanym zerwaniu odstęp się cofa, a sufit maleje", rt2.ping_interval == 1 and rt2._ceiling == 2, (rt2.ping_interval, rt2._ceiling))
rt2.stop()
# 4) ciekawostki: zdarzenie oznacza do pobrania
ac._facts_dirty = False
ac._on_rt_change(S.T_FACTS_SYNC, "UPDATE", {}, {})
check("zdarzenie o ciekawostkach oznacza je do pobrania", ac._facts_dirty is True)

print("\n[Realtime]")
events = []
ac._on_rt_change = lambda t, ty, rec, o: events.append((t, ty, rec.get("device_id")))
IDENT["v"] = ("Kasia", "child", "Kasia K")
ac._children_listeners.clear()
rt = ac.appwrite_realtime.RealtimeListener(ac._ensure_session, ["children", "fun_facts_sync"],
                                           lambda *a: events.append(a[:3]), lambda c, r: None)
rt.start()
for _ in range(60):
    if rt.connected: break
    time.sleep(0.2)
check("Realtime połączony", rt.connected, rt.last_error)
ac.send_command_to_device("Kasia", {"add_minutes": 7})
ac._upsert_row(S.T_FACTS_SYNC, "1", {"updated_at": 123})
time.sleep(1.5)
types_seen = {(e[0], e[1]) for e in events}
check("zdarzenie UPDATE children", ("children", "UPDATE") in types_seen, events)
check("zdarzenie UPDATE fun_facts_sync", ("fun_facts_sync", "UPDATE") in types_seen, events)
ac.delete_device("Kasia")
time.sleep(1)
check("zdarzenie DELETE children", ("children", "DELETE") in {(e[0], e[1]) for e in events})
check("tabela spoza subskrypcji nie przychodzi", not any(e[0] == "new_facts" for e in events))
rt.stop()

print("\n[migracja]")
p2 = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_appwrite.py"), "--port", str(PORT + 1), "--column-delay", "0.3"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT + 1}/_log", timeout=1).read(); break
    except Exception: time.sleep(0.1)
lo.CONSOLE = f"http://127.0.0.1:{PORT + 1}/v1"; lo.OAUTH = lo.CONSOLE + "/oauth2/console"
res2, err2 = connect()
check("drugi projekt założony", bool(res2) and res2["project_url"].endswith(str(PORT + 1) + "/v1"), err2)
ac._upsert_row(S.T_CHILDREN, S.row_id_for_device("Ala"), ac._encode_child({"device_id": "Ala", "daily_limit_minutes": 90, "weekly_limits": {"monday": 90}}))
out = ac.migrate(dict(STORE["cfg"]), dict(res2, project_url=res2["project_url"]))
check("migrate ok", out.get("ok") and out["stage"] == "done", out)
new_cfg = config_from(res2)
ok, row = ac._get_row(S.T_CHILDREN, S.row_id_for_device("Ala"), new_cfg)
check("dziecko skopiowane do nowej bazy", ok and row and row["daily_limit_minutes"] == 90 and json.loads(row["weekly_limits"]) == {"monday": 90}, row)

p.kill(); p2.kill()
print("\n" + ("WSZYSTKIE TESTY PRZESZŁY" if not failures else f"NIEUDANE: {failures}"))
sys.exit(1 if failures else 0)
