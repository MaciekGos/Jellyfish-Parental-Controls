"""
run_local_test.py - test end-to-end „Połącz z Appwrite” (PKCE, bez backendu)
na lokalnej atrapie Appwrite (fake_appwrite.py). Nie wymaga internetu ani konta.

    python local_test/run_local_test.py

Przechodzi przez scenariusze:
  1. jedna organizacja, sam PKCE, projekt tworzony (wariant A)  -> sukces
  2. dwie organizacje (strona wyboru w przeglądarce)           -> sukces
  3. projekt się „budzi” (503) i kolumny powstają z opóźnieniem -> ponawianie, sukces
  4. istniejący projekt (bez tworzenia duplikatu)              -> sukces
  5. istniejąca, częściowa baza -> uzupełnienie braków bez utraty danych
  6. tworzenie tylko wariantem B (teamId w body)               -> sukces
  7. tworzenie odrzucone -> projekt wybrany na ekranie zgody   -> sukces
  8. nowy projekt poza grantem -> projekt z ekranu zgody       -> sukces
  9. /token tylko JSON (formularz 415)                         -> sukces
 10. użytkownik anuluje logowanie                              -> błąd „anulowano”
 11. obcy `state` / obcy Host / niechciany /pick               -> odrzucone
„Przeglądarkę” udaje urllib: otwiera adres logowania i podąża za
przekierowaniem na http://127.0.0.1:PORT/callback - tak jak prawdziwa.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


FAKE_PORT, APP_PORT = _free_port(), _free_port()
os.environ.update({
    "JELLYFISHPC_APPWRITE_CONSOLE": f"http://127.0.0.1:{FAKE_PORT}/v1",
    "JELLYFISHPC_OAUTH_CLIENT_ID": "6ac9f2d5002816863b92",
    "JELLYFISHPC_OAUTH_PORT": str(APP_PORT),
    "JELLYFISHPC_DATA_ROOT": tempfile.mkdtemp(prefix="jf_localtest_data_"),
})
sys.path.insert(0, ROOT)
os.chdir(tempfile.mkdtemp(prefix="jf_localtest_"))     # paths.py tworzy foldery względem cwd poza Windowsem

import browser_open            # noqa: E402
import appwrite_local_oauth as lo   # noqa: E402
lo.ad.set_mode("direct")

lo.POLL_INTERVAL_S = 0.3
failures = []


def check(name, cond, detail=""):
    print(("  OK   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def start_fake(*flags):
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_appwrite.py"), "--port", str(FAKE_PORT), *flags],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{FAKE_PORT}/_log", timeout=1).read()
            return p
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("atrapa nie wystartowała")


def fake_log():
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE_PORT}/_log").read())


def run_flow(browser, hint=None, keep=False):
    """Uruchamia lo.start(); `browser(url)` udaje przeglądarkę. -> (result, error, statuses)"""
    out = {"result": None, "error": None, "statuses": []}
    done = threading.Event()
    browser_open.open_url = lambda url: (threading.Thread(target=browser, args=(url,), daemon=True).start(), True)[1]
    lo.start(out["statuses"].append,
             lambda r: (out.__setitem__("result", r), done.set()),
             lambda m: (out.__setitem__("error", m), done.set()), hint, keep)
    done.wait(40)
    time.sleep(0.8)   # niech odbiornik się zamknie przed następnym scenariuszem
    return out["result"], out["error"], out["statuses"]


def normal_browser(url, pick_org=None):
    # otwiera adres logowania (atrapa -> 302 na /callback); przy wyborze organizacji klika wskazany link
    body = urllib.request.urlopen(url, timeout=20).read().decode()
    if pick_org and "/pick?" in body:
        import re
        link = next(l for l in re.findall(r'href="([^"]+)"', body) if f"org={pick_org}" in l)
        urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}{link.replace('&amp;', '&')}", timeout=20).read()



def state():
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE_PORT}/_state").read())


def verify_backend(res, label=""):
    """Sprawdza, co flow faktycznie zbudował w atrapie."""
    pid = res["project_id"]
    db = state()["dbs"].get(pid, {}).get("jellyfish_pc", {}).get("tables", {})
    check(f"{label}5 tabel w bazie", sorted(db) == sorted(["children", "fun_facts_sync", "fun_facts_request", "new_facts", "time_requests"]), list(db))
    check(f"{label}kolumny children", {"device_id", "commands", "weekly_limits", "remaining_minutes"} <= set(db.get("children", {}).get("cols", [])))
    check(f"{label}wiersze startowe id=1", "1" in db.get("fun_facts_sync", {}).get("rows", {}) and "1" in db.get("fun_facts_request", {}).get("rows", {}))
    check(f"{label}użytkownik projektu założony", len(state()["users"].get(pid, [])) == 1)
    check(f"{label}sekret sesji w wyniku", res["session"]["session_secret"].startswith("sess-"))


print("\n[1] jedna organizacja, sam PKCE, nowy projekt (wariant A)")
fake = start_fake()
res, err, st = run_flow(normal_browser)
check("wynik dostarczony", bool(res), err)
if res:
    check("project_url z API projektu", res["project_url"] == f"http://127.0.0.1:{FAKE_PORT}/v1")
    check("project_id i database_id", res["project_id"].startswith("proj") and res["database_id"] == "jellyfish_pc")
    check("tokenu OAuth NIE w wyniku", "mgmt-" not in json.dumps(res))
    check("ID użytkownika (jawne) w wyniku", bool(res.get("account_user_id")))
    check("domyślnie hasła NIE zapamiętujemy (wynik ma sesję, bez e-maila i hasła)", bool(res["session"].get("session_secret")) and not res["session"].get("account_password") and not res["session"].get("account_email"), list(res["session"]))
    check("sesja z datą wygaśnięcia i wystawienia", res["session"]["session_expires_at"] > time.time() and res["session"]["session_issued_at"] > 0)
    check("statusy po kolei", st[:1] == ["awaiting_callback"] and "provisioning" in st and "finishing" in st, st)
    verify_backend(res)
lg = fake_log()
tok = [e for e in lg["log"] if e["p"] == "/v1/oauth2/console/token"]
check("wymiana tokena BEZ nagłówka Authorization (sam PKCE)", len(tok) == 1 and tok[0]["auth"] == "")
auth = [e for e in lg["log"] if e["p"] == "/v1/oauth2/console/authorize"]
check("zakresy z probe (tables/rows/users/sessions write)", auth and all(s in auth[0].get("scope", "") for s in ("project:tables.write", "project:rows.write", "project:users.write", "project:sessions.write", "organization:projects.write")))
fake.kill()

print("\n[2] dwie organizacje -> strona wyboru")
fake = start_fake("--orgs", "2")
res, err, st = run_flow(lambda u: normal_browser(u, pick_org="org-bbb"))
check("wynik dostarczony", bool(res), err)
check("status 'awaiting_project'", "awaiting_project" in st, st)
lg = fake_log()
mk = [e for e in lg["log"] if e["p"] == "/v1/projects" and e["m"] == "POST"]
check("projekt utworzony w wybranej organizacji", mk and mk[0]["org"] == "org-bbb", mk)
fake.kill()

print("\n[3] projekt się budzi (503) + kolumny z opóźnieniem")
fake = start_fake("--flaky", "2", "--column-delay", "2")
res, err, st = run_flow(normal_browser)
check("mimo błędów kończy się sukcesem", bool(res), err)
if res:
    verify_backend(res)
check("create database ponawiane", fake_log()["counts"]["db_create"] >= 2, fake_log()["counts"])
fake.kill()

print("\n[4] istniejący projekt -> bez duplikatu")
fake = start_fake("--existing")
res, err, st = run_flow(normal_browser)
check("wynik dostarczony", bool(res), err)
check("użyto istniejącego projektu", res and res["project_id"] == "existingref")
check("nie utworzono nowego projektu", fake_log()["counts"]["project_create"] == 0)
fake.kill()

print("\n[5] istniejąca, częściowa baza -> uzupełnienie braków bez utraty danych")
fake = start_fake("--existing-database")
res, err, st = run_flow(normal_browser)
check("wynik dostarczony", bool(res), err)
if res:
    check("użyto istniejącego projektu", res["project_id"] == "existingref")
    verify_backend(res, "uzupełniona ")
lg = fake_log()
db_gets = [e for e in lg["log"] if e["m"] == "GET" and e["p"] == "/v1/tablesdb/jellyfish_pc"]
db_posts = [e for e in lg["log"] if e["m"] == "POST" and e["p"] == "/v1/tablesdb"]
saved = state()["dbs"].get("existingref", {}).get("jellyfish_pc", {}).get("tables", {})
check("sprawdzono bazę bez próby tworzenia jej ponownie", bool(db_gets) and not db_posts, lg["counts"])
check("zachowano istniejący wiersz dziecka", "kept-child" in saved.get("children", {}).get("rows", {}))
facts_row = saved.get("fun_facts_sync", {}).get("rows", {}).get("1", {})
check("zachowano istniejące wartości wiersza startowego",
      facts_row.get("enabled") is False and facts_row.get("facts") == '["keep this data"]', facts_row)
fake.kill()

print("\n[6] tworzenie projektu tylko wariantem B (teamId w body)")
fake = start_fake("--create-variant", "B")
res, err, st = run_flow(normal_browser)
check("wynik dostarczony", bool(res), err)
fake.kill()

print("\n[7] tworzenie odrzucone -> projekt wybrany na ekranie zgody")
fake = start_fake("--no-create", "--granted-other")
res, err, st = run_flow(normal_browser)
check("użyto projektu z grantu", res and res["project_id"] == "pickedproj", err)
if res:
    verify_backend(res)
fake.kill()
fake = start_fake("--no-create")
res, err, st = run_flow(normal_browser)
check("bez projektu w grancie: czytelny błąd", res is None and err, err)
fake.kill()

print("\n[8] nowy projekt poza grantem -> projekt z ekranu zgody")
fake = start_fake("--create-outside-grant", "--granted-other")
res, err, st = run_flow(normal_browser)
check("użyto projektu z grantu, nie nowego", res and res["project_id"] == "pickedproj", err)
fake.kill()

print("\n[8] /token przyjmuje tylko JSON")
fake = start_fake("--json-only-token")
res, err, st = run_flow(normal_browser)
check("fallback na JSON działa", bool(res), err)
fake.kill()

print("\n[9] użytkownik anuluje logowanie")
fake = start_fake()
def cancel_browser(url):
    time.sleep(0.2)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/callback?error=access_denied&state={q['state'][0]}", timeout=10)
    except urllib.error.HTTPError:
        pass
res, err, st = run_flow(cancel_browser)
check("błąd 'anulowano', brak wyniku", res is None and err is not None, err)
fake.kill()

print("\n[10] ataki na lokalny odbiornik")
fake = start_fake()
codes = {}
def attacker_browser(url):
    time.sleep(0.2)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    def get(path, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{APP_PORT}{path}", headers={"Host": host} if host else {})
        try:
            return urllib.request.urlopen(req, timeout=10).status
        except urllib.error.HTTPError as e:
            return e.code
    codes["bad_state"] = get("/callback?code=EVIL&state=WRONGSTATE")
    codes["bad_host"] = get(f"/callback?code=EVIL&state={q['state'][0]}", host="evil.example.com")
    codes["pick_unexpected"] = get(f"/pick?org=org-aaa&state={q['state'][0]}")
    normal_browser(url)
res, err, st = run_flow(attacker_browser)
check("obcy state odrzucony (400)", codes.get("bad_state") == 400, codes)
check("obcy Host odrzucony (403)", codes.get("bad_host") == 403, codes)
check("/pick bez oczekiwanego wyboru odrzucony (400)", codes.get("pick_unexpected") == 400, codes)
check("prawdziwe logowanie po atakach nadal działa", bool(res), err)
fake.kill()

print("\n[11] ponowne połączenie z istniejącym użytkownikiem (nowe hasło, bez nowego konta)")
fake = start_fake()
res1, err, st = run_flow(normal_browser)
check("pierwsze połączenie", bool(res1), err)
users_before = len(state()["users"].get(res1["project_id"], [])) if res1 else -1
res2, err, st = run_flow(normal_browser, hint={"project_id": res1["project_id"], "user_id": res1["account_user_id"]})
check("ponowne połączenie się udało", bool(res2), err)
check("ten sam użytkownik, nowa sesja i nowe hasło", res2 and res2["account_user_id"] == res1["account_user_id"]
      and res2["session"]["session_secret"] != res1["session"]["session_secret"]
      and res2["session"]["session_secret"] != "")
check("nie założono nowego użytkownika", len(state()["users"].get(res1["project_id"], [])) == users_before)
check("hasło zresetowane przez API", fake_log()["counts"].get("pw_reset") == 1, fake_log()["counts"])
fake.kill()

print("\n[12] odnowienie z nieznanym użytkownikiem -> zakłada nowego")
fake = start_fake()
res1, err, st = run_flow(normal_browser)
res2, err, st = run_flow(normal_browser, hint={"project_id": res1["project_id"], "user_id": "nieistnieje"})
check("zapasowa ścieżka: nowy użytkownik i sesja", bool(res2) and res2["account_user_id"] != res1["account_user_id"], err)
fake.kill()

print("\n[13] świadomy wybór: zapamiętanie hasła do automatycznego odnawiania")
fake = start_fake()
res_k, err, st = run_flow(normal_browser, keep=True)
check("z zaznaczeniem wynik niesie e-mail i hasło (do zaszyfrowania przez brokera)", bool(res_k) and bool(res_k["session"].get("account_email")) and bool(res_k["session"].get("account_password")), err)
fake.kill()

print("\n" + ("WSZYSTKIE TESTY PRZESZŁY" if not failures else f"NIEUDANE: {failures}"))
sys.exit(1 if failures else 0)
