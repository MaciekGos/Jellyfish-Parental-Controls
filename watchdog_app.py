"""
watchdog_app.py -> kompilowany do JellyfishWatchdog.exe (patrz
1_build_exe.bat) albo uruchamiany bezposrednio jako
"pythonw.exe watchdog_app.py".

JEDEN proces SYSTEM (zarejestrowany jako zadanie w Harmonogramie Zadan,
trigger AtStartup, konto SYSTEM - patrz setup_watchdog.bat),
ktory zastepuje RAZEM stare zadania "JellyfishPC" (AtLogOn, per-konto) i
"JellyfishPCBroker" (AtStartup, SYSTEM) - Watchdog SAM uruchamia
JellyfishPC w kazdej aktywnej sesji, wiec osobne zadanie per-konto nie
jest juz potrzebne, a broker_server.py zostaje w repo TYLKO jako fallback
dla przypadkow, gdy ktos uruchamia main.py recznie/bez Watchdoga (patrz
uwaga nizej).

CO ROBI, KROK PO KROKU
------------------------
1. Przy starcie: folder_protect.protect_tree(paths.DATA_ROOT) - ustawia
   Deny dla kazdego zwyklego konta (BUILTIN\\Users) i Allow dla SYSTEM +
   Administratorzy na CALYM folderze danych. Samo-naprawcze - robione przy
   kazdym starcie Watchdoga, nie tylko raz przy instalacji.
2. W petli (co WATCHDOG_TICK_SECONDS): WTSEnumerateSessions - lista
   aktywnych (fizycznie zalogowanych) sesji Windows.
3. Dla kazdej takiej sesji, jesli nie mamy juz w niej zyjacej instancji
   JellyfishPC - uruchamiamy nowa, W TEJ SESJI (zeby okno bylo widoczne
   na pulpicie tego konta), ale TOKENEM SYSTEM "przesunietym" do tej
   sesji (SetTokenInformation TokenSessionId) zamiast zwyklym tokenem
   tego konta.

DLACZEGO TOKEN SYSTEM, A NIE TOKEN DANEGO KONTA (WAZNE, PRZECZYTAJ)
---------------------------------------------------------------------
folder_protect.py ustawia Deny dla BUILTIN\\Users na CALYM drzewie -
wlacznie z samymi plikami main.py / JellyfishPC.exe. Zwykle (nawet
administracyjne, jesli akurat nie liczy sie SYSTEM/Administratorzy)
konto NIE MOZE wiec juz samo odczytac tych plikow, zeby je uruchomic -
stad token danego konta by tu w ogole nie zadzialal. Token SYSTEM
"przesuniety" do sesji docelowej omija ten problem: sprawdzanie ACL przy
otwieraniu plikow odbywa sie wzgledem TEGO tokenu (SYSTEM -> Allow), a
sesja/stacja okien (STARTUPINFO.lpDesktop = "winsta0\\default" + sama
sesja w tokenie) decyduje tylko o tym, GDZIE proces jest widoczny -
to dwie niezalezne rzeczy w Windows.

UWAGA BEZPIECZENSTWA (przeczytaj przed zmiana tego mechanizmu)
-------------------------------------------------------------------
JellyfishPC uruchomiony w ten sposob ma PELNE uprawnienia SYSTEM - takie
same jak jadro systemu operacyjnego - niezaleznie od tego, na ktorym
pulpicie (rodzica czy dziecka) jest widoczny. To swiadomy wybor (poprzedni
projekt tego pliku uzywal zwyklego tokenu sesji + waskiego brokera tylko
dla 3 plikow w config\\ - bezpieczniejsze, ale nie spelnialo warunku "cala
zawartosc folderu ma byc Deny dla kazdego konta").
Realna konsekwencja: jesli w JellyfishPC albo ktorejs z jego zaleznosci
(pystray/Pillow/psutil/pygame/mss) kiedykolwiek znajdzie sie dziura
pozwalajaca na wykonanie dowolnego kodu (np. przez spreparowany plik,
zlosliwy input z sieci, itp.), DZIECKO dzialajace na tym
samym pulpicie moze przez nia posrednio przejac PELNA kontrole nad calym
komputerem - nie tylko wylaczyc kontrole rodzicielska. To NIE jest to
samo, co samo "konto dziecka bez uprawnien administratora" (te uprawnienia
konta - patrz windows_accounts.remove_admin_rights - dalej sa i pozostaja
odebrane; to ochrania przed tym, ZE dziecko cokolwiek recznie uruchomi
jako admin, ale nie ma wplywu na to, z jakim tokenem dziala JUZ URUCHOMIONY
przez nas proces JellyfishPC).

TOZSAMOSC KONTA - JELLYFISHPC_TARGET_SID / _USERNAME (WAZNE)
------------------------------------------------------------------
Skoro proces dziala z tokenem SYSTEM, nie moze juz sam rozpoznac "na
ktorym koncie Windows niby jest wyswietlany" przez `whoami /user` - to
zwrocioby SID SYSTEM (S-1-5-18), nie prawdziwy SID zalogowanego czlowieka.
Watchdog PRZEKAZUJE wiec te informacje jawnie, przez zmienne srodowiskowe
(patrz _launch_in_session): JELLYFISHPC_TARGET_SID, JELLYFISHPC_TARGET_USERNAME,
JELLYFISHPC_DATA_ROOT. windows_accounts.get_current_sid()/get_current_username()
i paths.py najpierw sprawdzaja te zmienne, zanim spadna do starej metody
(`whoami`/autodetekcja folderu) - patrz komentarze w tych plikach.
"""

import ctypes
import ctypes.wintypes
import os
import subprocess
import sys
import threading
import time
import traceback

import psutil
import pywintypes
import win32api
import win32con
import win32event
import win32pipe
import win32process
import win32security
import win32profile
import win32ts
import winerror

import paths
import folder_protect

try:
    import debug_log
except Exception:
    debug_log = None

TICK_SECONDS = 1

# Uprawnienia (Windows "privileges", NIE uprawnienia plikowe), ktore musza
# byc jawnie WLACZONE w naszym wlasnym tokenie SYSTEM zeby
# CreateProcessAsUser z "przesunieta sesja" zadzialalo - samo ich
# POSIADANIE przez konto SYSTEM to za malo, WinAPI wymaga zeby byly
# aktywne (enabled) w tokenie w momencie wywolania.
_REQUIRED_PRIVILEGES = [
    "SeTcbPrivilege",
    "SeAssignPrimaryTokenPrivilege",
    "SeIncreaseQuotaPrivilege",
    "SeBackupPrivilege",
    "SeRestorePrivilege",
    "SeSecurityPrivilege",
]

_running = {}  # session_id -> {"handle": PyHANDLE, "pid": int, "sid": str}

# Sesje, ktore CHOC RAZ mialy u nas zywy, sledzony proces (byly kluczem w
# _running). Patrz _tick()/RELAUNCH_CONFIRM_S nizej: debounce ma sens
# WYLACZNIE tu - dla sesji, ktora przed chwila miala proces i on zniknal
# (moze to byc prawdziwa awaria, moze to byc migniecie stanu sesji przy
# zamykaniu Windows). Sesja, ktora NIGDY nie miala u nas zadnego procesu
# (swiezy logon, dopiero co wlaczony/przypisany profil dziecka) nie ma tej
# dwuznacznosci - nie ma czego "debounce'owac", wiec startuje od razu.
_ever_tracked = set()

# session_id -> time.monotonic() kiedy PIERWSZY RAZ zauwazylismy, ze trzeba
# w niej odpalic nowa instancje (zaden zyjacy proces). Patrz _tick() i
# RELAUNCH_CONFIRM_S nizej - to jest debounce przeciwko fantomowym
# odpaleniom podczas zamykania Windows.
_pending_relaunch = {}

# Ile sekund sesja musi NIEPRZERWANIE wygladac na "trzeba odpalic", zanim
# watchdog faktycznie odpali w niej nowa instancje JellyfishPC.
#
# NAPRAWA: przy wylaczaniu komputera Windows zabija JellyfishPC.exe, ale
# WTSEnumerateSessions potrafi jeszcze przez kilka-kilkanascie sekund
# zglaszac te sama sesje jako "Active", zanim realnie zniknie. Watchdog
# (TICK_SECONDS=5) lapal ta luke i NATYCHMIAST odpalal swieza instancje
# tuz przed koncem zamykania systemu. Swieza instancja startuje z
# TimerEngine od zera (_warned_end=False w timer_engine.py) - a skoro
# pozostaly czas byl juz na 0 (dziecko wlasnie wyczerpalo limit), od razu
# odtwarzala dzwiek konca odliczania. Stad zglaszany dzwiek "timera 30-0"
# na ekranie wylaczania Windows, czasem 2 razy (kolejne odpalenie po
# kolejnym ticku, zanim sesja naprawde zniknela z listy aktywnych).
#
# Zamiast odpalac na PIERWSZYM ticku, w ktorym brakuje zywego procesu,
# czekamy RELAUNCH_CONFIRM_S sekund i odpalamy dopiero, jesli sesja WCIAZ
# wyglada na aktywna i wciaz bez zywego procesu - przy prawdziwym
# zamykaniu systemu sesja w tym oknie zwykle juz znika z listy aktywnych,
# wiec odpalenie samo sie anuluje. Koszt: przy prawdziwym odzyskiwaniu po
# awarii (proces sie wywalil, a komputer NIE jest wylaczany) restart jest
# opozniony o do RELAUNCH_CONFIRM_S sekund zamiast natychmiastowy - to
# akceptowalna cena za brak fantomowych odpalen/dzwiekow przy wylaczaniu.
RELAUNCH_CONFIRM_S = 12


def _log(msg: str, error: bool = True):
    line = f"[watchdog] {msg}"
    if not error:
        # Info/status (normalny przebieg dzialania) - NIE zapisujemy do
        # pliku logu, tylko ewentualnie na konsole (jesli akurat widoczna
        # przy recznym teście) - zeby log na dysku rosl TYLKO przy
        # faktycznych problemach, zgodnie z zyczeniem "tylko bledy".
        try:
            print(line, file=sys.stderr)
        except Exception:
            pass
        return
    if debug_log:
        try:
            debug_log.log(line)
            return
        except Exception:
            pass
    try:
        print(line, file=sys.stderr)
    except Exception:
        pass


def _enable_own_privileges():
    tok = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
    try:
        new_privs = []
        for name in _REQUIRED_PRIVILEGES:
            try:
                luid = win32security.LookupPrivilegeValue(None, name)
                new_privs.append((luid, win32con.SE_PRIVILEGE_ENABLED))
            except Exception as e:
                _log(f"nie udalo sie znalezc przywileju {name}: {e}")
        if new_privs:
            win32security.AdjustTokenPrivileges(tok, False, new_privs)
    finally:
        win32api.CloseHandle(tok)


def _target_process_matcher():
    """Jak rozpoznac, ze main program JUZ dziala (uzywane przez
    _find_existing_process do wykrycia instancji odpalonej ZANIM ten
    Watchdog wystartowal/zostal zrestartowany - patrz komentarz tam).
    Zwraca (frozen: bool, nazwa_lub_sciezka_do_dopasowania)."""
    if getattr(sys, "frozen", False):
        return True, "jellyfishpc.exe"
    return False, os.path.join(paths.APP_DIR, "main.py").lower()


def _resolve_launch_target():
    """Sciezka + gotowa linia komend do BEZPOSREDNIEGO uruchomienia
    JellyfishPC - bez posrednika cmd.exe + start.bat.

    POPRZEDNIO Watchdog odpalal `cmd.exe /c start.bat`, ktory z kolei
    odpalal `start "" pythonw.exe main.py` (albo JellyfishPC.exe) i
    NATYCHMIAST konczyl dzialanie. To TRZY posrednie warstwy (cmd.exe,
    wewnetrzne `start`, cudzyslowy w cmdline dla sciezek ze spacjami jak
    "C:\\Program Files\\...") i KAZDA z nich mogla cicho zawiesc bez
    zadnego bledu w logu (np. `start` nie moglo znalezc/odpalic celu) -
    stad przypadki "nic sie nie uruchomilo, a w logu pusto".

    TERAZ CreateProcessAsUser dostaje bezposrednio JellyfishPC.exe (albo
    pythonw.exe main.py w trybie deweloperskim) - kazdy blad na tym
    etapie leci przez normalny wyjatek Pythona i trafia do _log w
    _launch_in_session. Zwraca (cmdline, cwd, brakujaca_sciezka) - jesli
    cmdline is None, brakujaca_sciezka mowi czego zabraklo."""
    frozen, _ = _target_process_matcher()
    if frozen:
        exe_path = os.path.join(paths.APP_DIR, "JellyfishPC.exe")
        if not os.path.exists(exe_path):
            return None, None, exe_path
        return f'"{exe_path}"', paths.APP_DIR, None

    main_py = os.path.join(paths.APP_DIR, "main.py")
    if not os.path.exists(main_py):
        return None, None, main_py
    # pythonw.exe (bez konsoli) obok tego samego interpretera, ktorym
    # dziala Watchdog - a jesli go tam nie ma (np. venv bez pythonw),
    # spadamy na PATH.
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = "pythonw.exe"
    return f'"{pythonw}" "{main_py}"', paths.APP_DIR, None


def _get_exit_code(handle):
    try:
        return win32process.GetExitCodeProcess(handle)
    except Exception:
        return None


def _is_process_alive(handle) -> bool:
    return _get_exit_code(handle) == win32con.STILL_ACTIVE


def _session_id_of_pid(pid):
    """Sesja Windows, w ktorej dziala dany PID - uzywane TYLKO do
    dopasowania juz dzialajacego procesu do sesji, niezaleznie od tego,
    czy to my go uruchomilismy (patrz _find_existing_process)."""
    session_id = ctypes.wintypes.DWORD()
    ok = ctypes.windll.kernel32.ProcessIdToSessionId(
        ctypes.wintypes.DWORD(pid), ctypes.byref(session_id))
    return session_id.value if ok else None


def _process_token_sid(pid):
    """SID wlasciciela procesu albo None, gdy nie da sie odczytac."""
    hproc = None
    htok = None
    try:
        hproc = win32api.OpenProcess(
            win32con.PROCESS_QUERY_INFORMATION, False, pid)
        htok = win32security.OpenProcessToken(hproc, win32con.TOKEN_QUERY)
        sid, _attrs = win32security.GetTokenInformation(
            htok, win32security.TokenUser)
        return win32security.ConvertSidToStringSid(sid)
    except Exception:
        return None
    finally:
        for h in (htok, hproc):
            if h:
                try:
                    win32api.CloseHandle(h)
                except Exception:
                    pass


def _is_system_process(pid):
    """Czy proces naprawde dziala z tokenem SYSTEM (S-1-5-18)?

    Sama nazwa `jellyfishpc.exe` albo argument `main.py` nie wystarcza:
    dziecko moze uruchomic wlasny proces o tej nazwie i Watchdog uznalby,
    ze aplikacja juz dziala (a wiec nie wskrzesilby prawdziwej)."""
    return _process_token_sid(pid) == "S-1-5-18"


def _find_existing_process(session_id):
    """Szuka JUZ DZIALAJACEGO procesu JellyfishPC w danej sesji, zanim
    cokolwiek uruchomimy.

    PO CO TO JEST: _running to slownik TRZYMANY TYLKO W PAMIECI tego
    procesu Watchdoga. Jesli sam Watchdog zostanie zrestartowany (crash,
    aktualizacja, reczny restart zadania podczas testow) - albo jesli na
    jeden tick zgubimy sesje jako "Active" (np. chwilowe miganie stanu przy
    blokadzie ekranu) - tracimy WYLACZNIE swoja WIEDZE o tym, ze instancja
    juz dziala. Sam JellyfishPC.exe dalej dziala. Bez tego sprawdzenia
    _tick() widzialby "brak wpisu w _running dla tej sesji" i odpalalby
    DRUGA kopie OBOK juz dzialajacej - stad odczucie "Watchdog ciagle mi
    wlacza JellyfishPC.exe" (z kazdym takim zdarzeniem przybywa kolejna
    zywa instancja, zamiast miec zawsze dokladnie jedna na sesje)."""
    frozen, _target_name = _target_process_matcher()
    expected_exe = os.path.normcase(os.path.abspath(
        os.path.join(paths.APP_DIR, "JellyfishPC.exe")))
    expected_script = os.path.normcase(os.path.abspath(
        os.path.join(paths.APP_DIR, "main.py")))

    def _resolved(proc, arg):
        arg = (arg or "").strip('"')
        if not arg:
            return ""
        if not os.path.isabs(arg):
            try:
                arg = os.path.join(proc.cwd(), arg)
            except Exception:
                pass
        return os.path.normcase(os.path.abspath(arg))

    try:
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = proc.info["pid"]
                name = (proc.info.get("name") or "").lower()
                cmdline = proc.info.get("cmdline") or []

                if frozen:
                    if name != "jellyfishpc.exe":
                        continue
                    try:
                        real_exe = proc.exe()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                    if os.path.normcase(os.path.abspath(real_exe)) != expected_exe:
                        continue
                    # W trybie spakowanym aplikacja MUSI byc procesem SYSTEM
                    # (Watchdog uruchamia ja przeskokiem tokenu). Sam plik
                    # o tej samej nazwie uruchomiony przez dziecko nie jest
                    # prawdziwa aplikacja i nie moze blokowac restartu.
                    if not _is_system_process(pid):
                        continue
                else:
                    if name not in ("python.exe", "pythonw.exe"):
                        continue
                    if not cmdline:
                        continue
                    if not os.path.basename(cmdline[0]).lower().startswith("python"):
                        continue
                    # Dokladna sciezka skryptu, nie dowolny podciag "main.py".
                    if not any(_resolved(proc, c) == expected_script
                               for c in cmdline[1:]):
                        continue

                if _session_id_of_pid(pid) != session_id:
                    continue
                handle = win32api.OpenProcess(
                    win32con.PROCESS_QUERY_INFORMATION | win32con.SYNCHRONIZE,
                    False, pid)
                return pid, handle
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception as e:
        _log(f"nie udalo sie przeszukac listy procesow: {e}")
    return None, None


def _get_session_identity(session_id):
    """(sid, username) PRAWDZIWEGO konta zalogowanego w tej sesji - przez
    WTSQueryUserToken. UZYWANE TYLKO do odczytania tozsamosci/zbudowania
    bloku srodowiska - proces NIE jest uruchamiany tym tokenem (patrz
    _build_session_shifted_system_token)."""
    token = None
    try:
        token = win32ts.WTSQueryUserToken(session_id)
        user_sid, _attrs = win32security.GetTokenInformation(
            token, win32security.TokenUser)
        sid_str = win32security.ConvertSidToStringSid(user_sid)
        username, _domain, _use = win32security.LookupAccountSid(None, user_sid)
        return sid_str, username
    except Exception as e:
        _log(f"nie udalo sie odczytac tozsamosci sesji {session_id}: {e}")
        return None, None
    finally:
        if token:
            try:
                win32api.CloseHandle(token)
            except Exception:
                pass


def _build_session_shifted_system_token(session_id):
    """Duplikuje token WLASNEGO procesu (SYSTEM) jako token PODSTAWOWY, po
    czym 'przesuwa' go do docelowej sesji (SetTokenInformation
    TokenSessionId). Nowy proces uruchomiony tym tokenem ma pelne
    uprawnienia SYSTEM (do sprawdzania ACL na plikach), a jego
    okno/pulpit odpowiada docelowej sesji."""
    proc_token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_DUPLICATE | win32con.TOKEN_QUERY |
        win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_ASSIGN_PRIMARY)
    try:
        sa = pywintypes.SECURITY_ATTRIBUTES()
        # UWAGA (kolejnosc argumentow w pywin32 NIE jest 1:1 z C - i
        # latwo sie pomylic, bo oba "zle" parametry to liczby calkowite,
        # wiec Python nie zlapie pomylki na etapie typow):
        # (ExistingToken, ImpersonationLevel, DesiredAccess, TokenType,
        # TokenAttributes=None). ImpersonationLevel idzie PRZED
        # DesiredAccess.
        dup = win32security.DuplicateTokenEx(
            proc_token,
            win32security.SecurityImpersonation,
            win32con.TOKEN_ALL_ACCESS,
            win32security.TokenPrimary,
            sa,
        )
    finally:
        win32api.CloseHandle(proc_token)

    win32security.SetTokenInformation(
        dup, win32security.TokenSessionId, session_id)
    return dup


def _launch_in_session(session_id):
    real_sid, real_username = _get_session_identity(session_id)
    if not real_sid:
        _log(f"pomijam sesje {session_id} - nie udalo sie odczytac tozsamosci konta")
        return

    cmdline, cwd, missing = _resolve_launch_target()
    if cmdline is None:
        _log(f"nie znaleziono {missing!r} - nie mam czego uruchomic w sesji {session_id}")
        return

    launch_token = None
    user_token_for_env = None
    try:
        launch_token = _build_session_shifted_system_token(session_id)

        # Blok srodowiska odpowiedni dla TEGO konta (USERPROFILE/TEMP/itd.
        # - inaczej program dostalby zmienne SYSTEM, np. TEMP w
        # C:\Windows\Temp) - budowany na bazie PRAWDZIWEGO tokenu sesji,
        # nie tokenu, ktorym faktycznie uruchamiamy proces.
        env_dict = {}
        try:
            user_token_for_env = win32ts.WTSQueryUserToken(session_id)
            env_block = win32profile.CreateEnvironmentBlock(user_token_for_env, False)
            if isinstance(env_block, dict):
                env_dict.update(env_block)
        except Exception as e:
            _log(f"nie udalo sie zbudowac bloku srodowiska dla sesji {session_id}: {e}")

        env_dict["JELLYFISHPC_TARGET_SID"] = real_sid
        env_dict["JELLYFISHPC_TARGET_USERNAME"] = real_username or ""
        env_dict["JELLYFISHPC_DATA_ROOT"] = paths.DATA_ROOT

        startup = win32process.STARTUPINFO()
        startup.lpDesktop = "winsta0\\default"

        try:
            hProcess, hThread, pid, _tid = win32process.CreateProcessAsUser(
                launch_token,
                None,
                cmdline,
                None, None, False,
                win32con.CREATE_UNICODE_ENVIRONMENT,
                env_dict,
                cwd,
                startup,
            )
        except pywintypes.error as e:
            if e.winerror != winerror.ERROR_ACCESS_DENIED:
                raise
            # "Odmowa dostepu" na CreateProcessAsUser, mimo tokenu SYSTEM,
            # najczesciej ma jedna z dwoch przyczyn: (1) plik .exe zostal
            # PODMIENIONY (np. po nowym 1_build_exe.bat) PO tym, jak
            # folder_protect.protect_tree() dzialalo ostatni raz (przy
            # starcie Watchdoga) i - w rzadkich przypadkach (np. instalator/
            # kopiowanie ustawiajace WLASNY, jawny ACL na nowym pliku,
            # zamiast dziedziczyc go z folderu) - moze NIE miec jeszcze
            # naszego Allow(SYSTEM); (2) antywirus/EDR blokujacy start
            # procesu tokenem SYSTEM "przesunietym" do innej sesji - to
            # nietypowa technika, ktora bywa lapana przez heurystyki AV.
            # Dla (1) samo-naprawa (ponowne protect_tree) i JEDNA proba
            # ponowienia realnie pomaga; dla (2) nie pomoze, ale wtedy
            # log ponizej i tak mowi wprost, ze mimo tego nadal Odmowa
            # dostepu - patrz podpowiedz w _log ponizej.
            _log(f"Odmowa dostepu przy starcie {cmdline!r} w sesji {session_id} - "
                 f"probuje samo-naprawic ACL folderu danych i ponowic raz.")
            try:
                folder_protect.protect_tree(paths.DATA_ROOT)
            except Exception as heal_err:
                _log(f"samo-naprawa ACL nie powiodla sie: {heal_err}")
            try:
                hProcess, hThread, pid, _tid = win32process.CreateProcessAsUser(
                    launch_token,
                    None,
                    cmdline,
                    None, None, False,
                    win32con.CREATE_UNICODE_ENVIRONMENT,
                    env_dict,
                    cwd,
                    startup,
                )
            except pywintypes.error as e2:
                if e2.winerror == winerror.ERROR_ACCESS_DENIED:
                    _log(
                        f"nadal Odmowa dostepu przy starcie {cmdline!r} w sesji {session_id} "
                        f"PO samo-naprawie ACL - to NIE jest problem uprawnien pliku (SYSTEM "
                        f"ma Allow na calym {paths.DATA_ROOT!r}). Najbardziej prawdopodobne: "
                        f"antywirus/EDR blokuje start procesu tokenem SYSTEM przeniesionym do "
                        f"sesji innego konta (typowa heurystyka anty-malware). Sprawdz "
                        f"wylaczenia antywirusa dla {cmdline!r} i Windows Event Viewer -> "
                        f"Windows Logs -> Security, zdarzenie 4656/4688 z tym samym czasem - "
                        f"tam Windows zapisuje KONKRETNE uprawnienie, ktorego zabraklo."
                    )
                raise e2

        win32api.CloseHandle(hThread)
        # hProcess to TERAZ prawdziwy, docelowy proces (JellyfishPC.exe
        # albo pythonw.exe main.py) - odpalany bezposrednio, bez
        # posrednika cmd.exe/start.bat - wiec wpisujemy go do _running od
        # razu, zamiast czekac w okresie karencji az sie pojawi.
        _running[session_id] = {"handle": hProcess, "pid": pid, "sid": real_sid}
        _ever_tracked.add(session_id)
        _log(f"uruchomiono JellyfishPC bezposrednio w sesji {session_id} (konto {real_username}, PID {pid})", error=False)
    except Exception as e:
        _log(f"nie udalo sie uruchomic JellyfishPC w sesji {session_id}: {e}\n{traceback.format_exc()}")
    finally:
        if launch_token:
            try:
                win32api.CloseHandle(launch_token)
            except Exception:
                pass
        if user_token_for_env:
            try:
                win32api.CloseHandle(user_token_for_env)
            except Exception:
                pass


def _active_session_ids():
    ids = []
    try:
        for session in win32ts.WTSEnumerateSessions(win32ts.WTS_CURRENT_SERVER_HANDLE):
            if session.get("State") == win32ts.WTSActive:
                ids.append(session.get("SessionId"))
    except Exception as e:
        _log(f"WTSEnumerateSessions nieudane: {e}")
    return [s for s in ids if s is not None]


# ---------------------------------------------------------------------
# BROKER (JellyfishPCBroker.exe / broker_server.py)
# ---------------------------------------------------------------------
# Aplikacja (appwrite_direct._MODE == "broker" na Windows) wszystkie operacje
# na PIN-ie, roli i bazie Appwrite zleca procesowi brokera przez nazwany potok
# \\.\pipe\JellyfishPCBroker. Instalator i setup_watchdog.bat USUWAJA stare
# zadanie "JellyfishPCBroker", a Watchdog wczesniej brokera nie uruchamial -
# stad bład kreatora: "Nie mozna polaczyc sie z broker_server.py: (2,
# 'CreateFile', ...)". Watchdog i tak dziala jako SYSTEM (jak broker), wiec
# pilnuje tez jego.
BROKER_PIPE = r"\\.\pipe\JellyfishPCBroker"
BROKER_MIN_RESTART_S = 30          # nie czesciej niz co tyle s. (ochrona przed petla przy crashu)
_broker_proc = None
_broker_last_start = 0.0


def _broker_pipe_exists() -> bool:
    try:
        win32pipe.WaitNamedPipe(BROKER_PIPE, 50)
        return True
    except pywintypes.error as e:
        # ERROR_SEM_TIMEOUT (121) = potok istnieje, ale chwilowo zajety
        return e.winerror == 121
    except Exception:
        return False


def _ensure_broker():
    global _broker_proc, _broker_last_start
    if _broker_proc is not None and _broker_proc.poll() is not None:
        _log(f"broker zakonczyl dzialanie (kod wyjscia: {_broker_proc.returncode})")
        _broker_proc = None
    if _broker_proc is not None:
        return                                  # nasz broker zyje (potok moze sie jeszcze tworzyc)
    if _broker_pipe_exists():
        return                                  # ktos inny (np. stare zadanie) juz go uruchomil
    now = time.monotonic()
    if now - _broker_last_start < BROKER_MIN_RESTART_S:
        return
    _broker_last_start = now

    frozen, _ = _target_process_matcher()
    if frozen:
        cmd = [os.path.join(paths.APP_DIR, "JellyfishPCBroker.exe")]
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        cmd = [pyw if os.path.exists(pyw) else sys.executable,
               os.path.join(paths.APP_DIR, "broker_server.py")]
    if not os.path.exists(cmd[0]) or (not frozen and not os.path.exists(cmd[1])):
        _log(f"BLAD: nie znaleziono brokera do uruchomienia: {cmd}")
        return
    try:
        _broker_proc = subprocess.Popen(
            cmd, cwd=paths.APP_DIR, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True)
        _log(f"uruchomiono brokera (pid {_broker_proc.pid})", error=False)
    except Exception as e:
        _log(f"BLAD uruchamiania brokera {cmd}: {e}\n{traceback.format_exc()}")


def _tick():
    try:
        _ensure_broker()
    except Exception as e:
        _log(f"BLAD pilnowania brokera: {e}")
    active = set(_active_session_ids())

    # Najpierw sprzatanie: zdejmujemy ze sledzenia TYLKO wpisy, ktorych
    # proces FAKTYCZNIE juz nie zyje - nigdy tylko dlatego, ze sesja
    # chwilowo nie zostala zglosza jako "Active" (np. krotkie miganie
    # stanu przy blokadzie ekranu). Zdjecie zywego wpisu bez powodu byloby
    # utrata wiedzy o dzialajacym procesie -> przy nastepnym ticku
    # wygladaloby to na "trzeba uruchomic", czyli DUBLOWANIE instancji.
    for session_id, info in list(_running.items()):
        if _is_process_alive(info["handle"]):
            continue
        code = _get_exit_code(info["handle"])
        try:
            win32api.CloseHandle(info["handle"])
        except Exception:
            pass
        _log(f"instancja w sesji {session_id} zakonczyla dzialanie (kod wyjscia: {code})")
        _running.pop(session_id, None)

    # Sesje, ktore juz naprawde nie sa aktywne (wylogowanie/przelaczenie
    # konta) - przestajemy pilnowac ich uruchamiania (jesli proces w nich
    # nadal zyje, zostawiamy go w spokoju - nie zabijamy na sile). Usuwamy
    # tez z _ever_tracked: Windows POTRAFI ponownie uzyc tego samego
    # session_id dla zupelnie NOWEGO, pozniejszego logonu - gdybysmy
    # zostawili stary wpis, taki nowy logon bylby mylnie traktowany jako
    # "juz kiedys mial tu proces" i dostawalby niepotrzebny debounce.
    for old_session in list(_running.keys()):
        if old_session not in active:
            _running.pop(old_session, None)
            _ever_tracked.discard(old_session)

    # Sesje, ktore zniknely z listy aktywnych, zanim doczekalismy sie
    # potwierdzenia z RELAUNCH_CONFIRM_S - to najczesciej wlasnie
    # przypadek "to jednak bylo zamykanie/wylogowanie, nie awaria".
    # Odpalenie samo sie anuluje.
    for old_session in list(_pending_relaunch.keys()):
        if old_session not in active:
            _pending_relaunch.pop(old_session, None)

    for session_id in active:
        if session_id in _running:
            _pending_relaunch.pop(session_id, None)
            continue  # juz mamy zywa, sledzona instancje w tej sesji

        # Zawsze najpierw sprawdz realnie dzialajace procesy: to jedyny
        # pewny sposob wykrycia, ze main program JUZ dziala (np. odpalony
        # recznie, albo po restarcie samego Watchdoga, ktory zgubil caly
        # stan w pamieci).
        pid, handle = _find_existing_process(session_id)
        if handle:
            _log(f"w sesji {session_id} juz dziala main program (PID {pid}) - przejmuje sledzenie", error=False)
            _running[session_id] = {"handle": handle, "pid": pid, "sid": None}
            _ever_tracked.add(session_id)
            _pending_relaunch.pop(session_id, None)
            continue

        # NAPRAWA (profil dopiero co wlaczony/zalogowany czekal do
        # RELAUNCH_CONFIRM_S ~12 s + do TICK_SECONDS na pierwszy start):
        # debounce ponizej ma sens WYLACZNIE dla sesji, ktora CHWILE
        # WCZESNIEJ miala u nas zywy proces i on zniknal - patrz komentarz
        # przy RELAUNCH_CONFIRM_S i _ever_tracked na gorze pliku. Swieza
        # sesja (nowy logon, dopiero co przypisany/wlaczony profil
        # dziecka) nigdy tu nie byla - nie ma zadnej dwuznacznosci
        # "koniec dzialania czy zamykanie Windows" do rozstrzygniecia,
        # wiec startuje juz na PIERWSZYM ticku, w ktorym ja widzimy.
        if session_id not in _ever_tracked:
            _launch_in_session(session_id)
            continue

        # Debounce - patrz komentarz przy RELAUNCH_CONFIRM_S na gorze pliku.
        first_seen = _pending_relaunch.get(session_id)
        if first_seen is None:
            _pending_relaunch[session_id] = time.monotonic()
            continue
        if time.monotonic() - first_seen < RELAUNCH_CONFIRM_S:
            continue

        _pending_relaunch.pop(session_id, None)
        _launch_in_session(session_id)


def main():
    # Startup + logon triggers cover both cold boot and Windows Fast Startup.
    # The global mutex makes those triggers mutually exclusive.
    mutex = win32event.CreateMutex(None, False, "Global\\JellyfishPCWatchdogSingleton")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        _log("inna instancja Watchdoga juz dziala - konczę te.", error=False)
        return

    _log("startuje jako SYSTEM.", error=False)
    try:
        _enable_own_privileges()
    except Exception as e:
        _log(f"BLAD wlaczania przywilejow: {e}\n{traceback.format_exc()}")

    # NAPRAWA (aplikacja po instalacji/restarcie startowala az do ~30 s):
    # protect_tree() przechodzi PO KAZDYM pliku/podfolderze calego drzewa
    # paths.DATA_ROOT (a teraz drzewo to takze caly zbudowany PyInstallerem
    # katalog programu - setki DLL/plikow) i na kazdym z osobna woła
    # synchroniczne SetNamedSecurityInfo. Wczesniej to wywolanie blokowalo
    # WEJSCIE do petli _tick() ponizej - czyli Watchdog nie sprawdzal ani
    # razu, czy jest juz aktywna sesja do ktorej trzeba wystartowac
    # JellyfishPC, dopoki caly, potencjalnie kilkunasto-kilkudziesieciosekundowy
    # przeglad ACL sie nie skonczyl. Stad "program strasznie wolno sie
    # wlacza po instalacji". Samo wywolanie jest tu i tak nadal potrzebne
    # (samo-naprawa ACL na wypadek, gdyby cos je zresetowalo), ale nie MUSI
    # blokowac startu: _launch_in_session() ma juz wlasny, samodzielny
    # fallback (patrz "Odmowa dostepu" wyzej) ktory sam, synchronicznie,
    # ponawia protect_tree() TYLKO wtedy, gdy faktycznie okaze sie
    # potrzebny (plik jeszcze bez Allow(SYSTEM)) - wiec przeniesienie tego
    # startowego wywolania do watku w tle jest bezpieczne: w najgorszym
    # wypadku pierwsze uruchomienie w danej sesji zrobi jedna dodatkowa,
    # szybka samo-naprawe zamiast czekac na te tutaj.
    def _protect_tree_bg():
        try:
            folder_protect.protect_tree(paths.DATA_ROOT)
        except Exception as e:
            _log(f"BLAD ustawiania uprawnien folderu: {e}\n{traceback.format_exc()}")

    threading.Thread(target=_protect_tree_bg, daemon=True, name="ProtectTreeStartup").start()

    while True:
        try:
            _tick()
        except Exception as e:
            _log(f"BLAD w petli glownej: {e}\n{traceback.format_exc()}")
        time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    main()
