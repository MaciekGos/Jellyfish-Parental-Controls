"""
windows_accounts.py - integracja z kontami użytkowników Windows.

Odpowiada za:
- odczyt SID konta, na którym w danej chwili działa aplikacja,
- wylistowanie wszystkich lokalnych kont Windows na komputerze (z SID
  i informacją czy dane konto ma uprawnienia administratora),
- zdjęcie uprawnień administratora z konta (wymagane dla kont dzieci -
  konto dziecka NIE MOŻE być administratorem, bo mogłoby samo wyłączyć
  kontrolę rodzicielską).

Podstawowa metoda listowania kont idzie bezpośrednio przez natywne WinAPI
(ctypes: NetUserEnum / NetLocalGroupGetMembers) - bez odpalania
PowerShella jako osobnego procesu. Okazało się, że na części systemów
Get-LocalUser uruchamiany w tle (subprocess bez konsoli) zwraca cicho
pustą listę mimo kodu wyjścia 0, mimo że ten sam cmdlet w normalnym oknie
PowerShella działa poprawnie - WinAPI nie ma tego problemu, bo nie
zależy od żadnego zewnętrznego procesu/konsoli.
PowerShell/CIM/net user zostają jako metody zapasowe, gdyby WinAPI z
jakiegoś powodu zawiodło (np. brak uprawnień do wywołań Net*).
"""

import ctypes
import json
import os
import subprocess
import sys

try:
    from ctypes import wintypes
except Exception:
    wintypes = None

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_IS_WINDOWS = sys.platform.startswith("win")

try:
    _netapi32 = ctypes.WinDLL("netapi32", use_last_error=True) if _IS_WINDOWS else None
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True) if _IS_WINDOWS else None
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if _IS_WINDOWS else None
    _wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True) if _IS_WINDOWS else None
except Exception:
    _netapi32 = _advapi32 = _kernel32 = _wtsapi32 = None

# Wartości enuma WTS_CONNECTSTATE_CLASS (wtsapi32.h) - interesuje nas
# tylko WTSActive (0): sesja jest fizycznie aktywna (podłączona do
# konsoli i NIE odłączona przez Szybkie przełączanie użytkowników).
_WTS_CONNECT_STATE_CLASS = {
    0: "Active", 1: "Connected", 2: "ConnectQuery", 3: "Shadow",
    4: "Disconnected", 5: "Idle", 6: "Listen", 7: "Reset",
    8: "Down", 9: "Init",
}
_WTS_ACTIVE = 0
_WTS_CONNECT_STATE_INFO_CLASS = 8  # WTSConnectState
# WTSUserName: nazwa konta zalogowanego w sesji. Na EKRANIE LOGOWANIA jest
# pusta, choć sama sesja konsoli ma stan WTSActive - patrz is_user_logged_on().
_WTS_USERNAME_INFO_CLASS = 5
_WTS_CURRENT_SERVER_HANDLE = 0
# Żeby nieudany odczyt WTSUserName nie spamował logu co sekundę.
_logon_query_failed_logged = False

_MAX_PREFERRED_LENGTH = 0xFFFFFFFF
_FILTER_NORMAL_ACCOUNT = 2
_UF_ACCOUNTDISABLE = 0x0002
_ADMINISTRATORS_SID = "S-1-5-32-544"

if wintypes is not None:
    class _USER_INFO_1(ctypes.Structure):
        _fields_ = [
            ("usri1_name", wintypes.LPWSTR),
            ("usri1_password", wintypes.LPWSTR),
            ("usri1_password_age", wintypes.DWORD),
            ("usri1_priv", wintypes.DWORD),
            ("usri1_home_dir", wintypes.LPWSTR),
            ("usri1_comment", wintypes.LPWSTR),
            ("usri1_flags", wintypes.DWORD),
            ("usri1_script_path", wintypes.LPWSTR),
        ]

    class _LOCALGROUP_INFO_0(ctypes.Structure):
        _fields_ = [("lgrpi0_name", wintypes.LPWSTR)]

    class _LOCALGROUP_MEMBERS_INFO_1(ctypes.Structure):
        _fields_ = [
            ("lgrmi1_sid", ctypes.c_void_p),
            ("lgrmi1_sidusage", wintypes.DWORD),
            ("lgrmi1_name", wintypes.LPWSTR),
        ]

if _IS_WINDOWS and _netapi32 is not None:
    # Bez jawnych argtypes ctypes traktuje duże 64-bitowe wskaźniki jako
    # zwykły 32-bitowy int przy wywołaniu i wywala się OverflowErrorem -
    # stąd te deklaracje są konieczne, nie kosmetyczne.
    _PDWORD = ctypes.POINTER(wintypes.DWORD)
    _PVOIDP = ctypes.POINTER(ctypes.c_void_p)
    _PULONG = ctypes.POINTER(ctypes.c_ulong)

    _netapi32.NetUserEnum.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        _PVOIDP, wintypes.DWORD, _PDWORD, _PDWORD, _PDWORD]
    _netapi32.NetUserEnum.restype = wintypes.DWORD

    _netapi32.NetApiBufferFree.argtypes = [ctypes.c_void_p]
    _netapi32.NetApiBufferFree.restype = wintypes.DWORD

    _netapi32.NetLocalGroupEnum.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD,
        _PVOIDP, wintypes.DWORD, _PDWORD, _PDWORD, _PULONG]
    _netapi32.NetLocalGroupEnum.restype = wintypes.DWORD

    _netapi32.NetLocalGroupGetMembers.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        _PVOIDP, wintypes.DWORD, _PDWORD, _PDWORD, _PULONG]
    _netapi32.NetLocalGroupGetMembers.restype = wintypes.DWORD

if _IS_WINDOWS and _advapi32 is not None:
    _advapi32.LookupAccountNameW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    _advapi32.LookupAccountNameW.restype = wintypes.BOOL

    _advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

if _IS_WINDOWS and _kernel32 is not None:
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    _kernel32.WTSGetActiveConsoleSessionId.argtypes = []
    _kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD

    _kernel32.ProcessIdToSessionId.argtypes = [
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.ProcessIdToSessionId.restype = wintypes.BOOL

if _IS_WINDOWS and _wtsapi32 is not None:
    _wtsapi32.WTSQuerySessionInformationW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
    _wtsapi32.WTSQuerySessionInformationW.restype = wintypes.BOOL

    _wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    _wtsapi32.WTSFreeMemory.restype = None


def _log_error(context: str, detail: str) -> None:
    """Zapisuje błąd do wspólnego logu app_debug.log, żeby dało się
    zdiagnozować dlaczego lista kont wyszła pusta (błędy PowerShella są
    inaczej połykane po cichu)."""
    import debug_log
    debug_log.log(f"windows_accounts:{context}", detail=detail)


def _lookup_sid(name: str) -> str:
    """Nazwa konta/grupy lokalnej -> string SID (np. 'S-1-5-21-...'),
    przez WinAPI (LookupAccountNameW + ConvertSidToStringSidW)."""
    if not _IS_WINDOWS or not name:
        return ""
    try:
        sid_size = wintypes.DWORD(0)
        domain_size = wintypes.DWORD(0)
        sid_type = wintypes.DWORD(0)
        _advapi32.LookupAccountNameW(
            None, name, None, ctypes.byref(sid_size),
            None, ctypes.byref(domain_size), ctypes.byref(sid_type))
        if sid_size.value == 0:
            return ""
        sid_buf = ctypes.create_string_buffer(sid_size.value)
        domain_buf = ctypes.create_unicode_buffer(domain_size.value or 1)
        ok = _advapi32.LookupAccountNameW(
            None, name, sid_buf, ctypes.byref(sid_size),
            domain_buf, ctypes.byref(domain_size), ctypes.byref(sid_type))
        if not ok:
            return ""
        sid_str_ptr = ctypes.c_wchar_p()
        if not _advapi32.ConvertSidToStringSidW(sid_buf, ctypes.byref(sid_str_ptr)):
            return ""
        sid_str = sid_str_ptr.value or ""
        _kernel32.LocalFree(sid_str_ptr)
        return sid_str
    except Exception as e:
        _log_error("lookup_sid", f"name={name!r} err={e}")
        return ""


def _find_admin_group_name() -> str | None:
    """Znajduje LOKALNĄ nazwę grupy Administratorzy (różni się w zależności
    od języka Windows: 'Administrators' / 'Administratorzy' / itd.) po jej
    dobrze znanym SID S-1-5-32-544, żeby nie zgadywać nazwy po stringu."""
    if not _IS_WINDOWS or _netapi32 is None:
        return None
    buf = ctypes.c_void_p()
    entries_read = wintypes.DWORD(0)
    total_entries = wintypes.DWORD(0)
    resume_handle = ctypes.c_ulong(0)
    try:
        rc = _netapi32.NetLocalGroupEnum(
            None, 0, ctypes.byref(buf), _MAX_PREFERRED_LENGTH,
            ctypes.byref(entries_read), ctypes.byref(total_entries),
            ctypes.byref(resume_handle))
        if rc != 0 or not buf.value:
            _log_error("find_admin_group", f"NetLocalGroupEnum rc={rc}")
            return None
        arr = ctypes.cast(
            buf, ctypes.POINTER(_LOCALGROUP_INFO_0 * entries_read.value)).contents
        for g in arr:
            name = g.lgrpi0_name
            if name and _lookup_sid(name) == _ADMINISTRATORS_SID:
                return name
        return None
    except Exception as e:
        _log_error("find_admin_group_exc", str(e))
        return None
    finally:
        if buf.value:
            _netapi32.NetApiBufferFree(buf)


def _list_admin_sids_via_winapi(group_name: str | None) -> set:
    if not _IS_WINDOWS or _netapi32 is None or not group_name:
        return set()
    buf = ctypes.c_void_p()
    entries_read = wintypes.DWORD(0)
    total_entries = wintypes.DWORD(0)
    resume_handle = ctypes.c_ulong(0)
    sids = set()
    try:
        rc = _netapi32.NetLocalGroupGetMembers(
            None, group_name, 1, ctypes.byref(buf), _MAX_PREFERRED_LENGTH,
            ctypes.byref(entries_read), ctypes.byref(total_entries),
            ctypes.byref(resume_handle))
        if rc != 0 or not buf.value:
            _log_error("list_admin_sids_winapi", f"rc={rc} group={group_name!r}")
            return set()
        arr = ctypes.cast(
            buf, ctypes.POINTER(_LOCALGROUP_MEMBERS_INFO_1 * entries_read.value)).contents
        for m in arr:
            if not m.lgrmi1_sid:
                continue
            sid_str_ptr = ctypes.c_wchar_p()
            if _advapi32.ConvertSidToStringSidW(m.lgrmi1_sid, ctypes.byref(sid_str_ptr)):
                if sid_str_ptr.value:
                    sids.add(sid_str_ptr.value)
                _kernel32.LocalFree(sid_str_ptr)
        return sids
    except Exception as e:
        _log_error("list_admin_sids_winapi_exc", str(e))
        return set()
    finally:
        if buf.value:
            _netapi32.NetApiBufferFree(buf)


def _list_local_users_via_winapi() -> list:
    """Główna metoda: enumeruje konta lokalne przez NetUserEnum (WinAPI),
    bez odpalania żadnego procesu PowerShella."""
    if not _IS_WINDOWS or _netapi32 is None:
        return []
    buf = ctypes.c_void_p()
    entries_read = wintypes.DWORD(0)
    total_entries = wintypes.DWORD(0)
    resume_handle = wintypes.DWORD(0)
    raw_users = []
    try:
        rc = _netapi32.NetUserEnum(
            None, 1, _FILTER_NORMAL_ACCOUNT, ctypes.byref(buf),
            _MAX_PREFERRED_LENGTH, ctypes.byref(entries_read),
            ctypes.byref(total_entries), ctypes.byref(resume_handle))
        if rc != 0 or not buf.value:
            _log_error("list_local_users_winapi", f"NetUserEnum rc={rc}")
            return []
        arr = ctypes.cast(
            buf, ctypes.POINTER(_USER_INFO_1 * entries_read.value)).contents
        for u in arr:
            if u.usri1_name:
                raw_users.append((u.usri1_name, bool(u.usri1_flags & _UF_ACCOUNTDISABLE)))
    except Exception as e:
        _log_error("list_local_users_winapi_exc", str(e))
        return []
    finally:
        if buf.value:
            _netapi32.NetApiBufferFree(buf)

    if not raw_users:
        return []

    return [{"Name": name, "SID": _lookup_sid(name), "Enabled": not disabled}
            for name, disabled in raw_users]


def _run(cmd: list, timeout: int = 15):
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=_NO_WINDOW,
        )
        # proc.stdout/stderr powinny zawsze być stringami (text=True), ale w
        # praktyce (np. gdy "powershell" rozwiązuje się przez alias
        # wykonawczy Windows zamiast realnego exe) potrafią wrócić jako
        # None mimo capture_output=True - nigdy nie zwracamy None dalej.
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except Exception as e:
        return -1, "", str(e)


def _run_powershell(script: str, timeout: int = 20):
    return _run(
        ["powershell", "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
    )


def _fallback_local_id() -> str:
    """Ostatnia deska ratunku, gdy nie da się odczytać prawdziwego SID przez
    `whoami` (np. ograniczenia środowiska/uprawnień, awaria podprocesu).

    KRYTYCZNE: poprzednio w takim wypadku ConfigManager wracał do jednego,
    WSPÓLNEGO dla całego komputera pliku (paths.SETTINGS_FILE) - jeśli SID
    zawiódł jednocześnie dla konta rodzica i konta dziecka (albo dwóch
    różnych dzieci), oba konta zaczynały czytać/zapisywać DOKŁADNIE ten sam
    plik czasu, czyli rodzic (albo jedno dziecko) mógł realnie zużywać czas
    przypisany innemu dziecku. Żeby to wykluczyć, generujemy i zapisujemy
    trwały, unikalny identyfikator w katalogu profilu BIEŻĄCEGO,
    zalogowanego użytkownika Windows (%LOCALAPPDATA%, który jest z
    definicji osobny dla każdego konta) - więc nawet gdy `whoami` zawiedzie,
    każde konto nadal dostaje własny, stabilny identyfikator zamiast
    wspólnego pliku."""
    if _IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    marker_dir = os.path.join(base, "JellyfishPC")
    marker_file = os.path.join(marker_dir, "local_identity.json")
    try:
        os.makedirs(marker_dir, exist_ok=True)
        if os.path.exists(marker_file):
            with open(marker_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            lid = (data or {}).get("local_id")
            if lid:
                return lid
        import uuid
        lid = "LOCALID-" + uuid.uuid4().hex
        with open(marker_file, "w", encoding="utf-8") as f:
            json.dump({"local_id": lid}, f)
        return lid
    except Exception as e:
        _log_error("fallback_local_id", str(e))
        # Absolutna ostateczność: wciąż lepsze niż stała, wspólna wartość -
        # nie jest trwałe między uruchomieniami, ale nie jest też
        # współdzielone między różnymi kontami/procesami.
        import uuid
        return "LOCALID-" + uuid.uuid4().hex


def get_current_sid() -> str | None:
    """SID konta Windows, na którym aktualnie działa aplikacja - a jeśli
    prawdziwego SID nie da się odczytać, unikalny identyfikator zapasowy
    (patrz _fallback_local_id) - NIGDY None/pusty na Windows, żeby
    ConfigManager nigdy nie musiał wracać do wspólnego pliku ustawień
    (patrz błąd „współdzielony czas między użytkownikami”).

    UWAGA (watchdog_app.py): jeśli ten proces został uruchomiony przez
    JellyfishWatchdog, działa z tokenem SYSTEM "przesuniętym" do sesji
    danego konta - `whoami /user` zwróciłby więc SID SYSTEM
    (S-1-5-18), NIE prawdziwy SID zalogowanego człowieka. Watchdog
    przekazuje prawdziwy SID jawnie przez zmienną środowiskową
    JELLYFISHPC_TARGET_SID - sprawdzamy ją najpierw, zanim w ogóle
    spróbujemy `whoami` (który w tym scenariuszu dałby błędną
    odpowiedź, nie brak odpowiedzi - nie moglibyśmy tego wykryć po
    fakcie)."""
    override = os.environ.get("JELLYFISHPC_TARGET_SID")
    if override:
        return override
    if not _IS_WINDOWS:
        # Linux: UID jest stabilny i unikalny dla konta, więc profile
        # (limity/czas) nie mieszają się między użytkownikami.
        try:
            return f"linux-{os.getuid()}"
        except Exception:
            return _fallback_local_id()
    code, out, _ = _run(["whoami", "/user", "/fo", "csv", "/nh"])
    if code == 0 and out.strip():
        try:
            line = out.strip().splitlines()[-1]
            parts = [p.strip('"') for p in line.split('","')]
            sid = parts[-1].strip('"').strip()
            if sid.startswith("S-1-"):
                return sid
        except Exception:
            pass
    _log_error("get_current_sid",
               "whoami nie zwrócił poprawnego SID - używam identyfikatora zapasowego")
    return _fallback_local_id()


def get_current_username() -> str:
    # Patrz komentarz w get_current_sid() - ten sam powod (token SYSTEM
    # "przesuniety" do sesji przez watchdog_app.py sprawia, ze `whoami`
    # zwrocilby nazwe konta SYSTEM, nie prawdziwego uzytkownika).
    override = os.environ.get("JELLYFISHPC_TARGET_USERNAME")
    if override:
        return override
    if not _IS_WINDOWS:
        import getpass
        return getpass.getuser()
    code, out, _ = _run(["whoami"])
    if code == 0 and out.strip():
        name = out.strip().split("\\")[-1]
        return name
    import getpass
    return getpass.getuser()


def _list_local_users_via_getlocaluser() -> list:
    script = "Get-LocalUser | Select-Object Name, SID, Enabled | ConvertTo-Json -Compress"
    code, out, err = _run_powershell(script)
    out = out or ""
    if code != 0 or not out.strip():
        _log_error("list_local_users:get-localuser", f"code={code} err={err!r} out={out!r}")
        return []
    try:
        data = json.loads(out)
    except Exception as e:
        _log_error("list_local_users:json", f"{e}: out={out!r}")
        return []
    if isinstance(data, dict):
        data = [data]
    return [{"Name": u.get("Name", ""), "SID": u.get("SID", ""),
             "Enabled": u.get("Enabled", True)} for u in data]


def _list_local_users_via_cim() -> list:
    """Zapasowa metoda #1: WMI/CIM. Działa w części przypadków, gdzie
    Get-LocalUser (nowszy moduł Microsoft.PowerShell.LocalAccounts) milczy
    pod zwykłym kontem - np. z powodu polityk grupowych ograniczających ten
    konkretny moduł."""
    script = (
        "Get-CimInstance -ClassName Win32_UserAccount "
        "-Filter \"LocalAccount='True'\" "
        "| Select-Object Name, SID, Disabled "
        "| ConvertTo-Json -Compress"
    )
    code, out, err = _run_powershell(script)
    out = out or ""
    if code != 0 or not out.strip():
        _log_error("list_local_users:cim", f"code={code} err={err!r} out={out!r}")
        return []
    try:
        data = json.loads(out)
    except Exception as e:
        _log_error("list_local_users:cim_json", f"{e}: out={out!r}")
        return []
    if isinstance(data, dict):
        data = [data]
    return [{"Name": u.get("Name", ""), "SID": u.get("SID", ""),
             "Enabled": not bool(u.get("Disabled", False))} for u in data]


def _list_local_users_via_net() -> list:
    """Zapasowa metoda #2: klasyczne `net user` + `wmic useraccount` do
    dociągnięcia SID-ów. Najbardziej prymitywna, ale działa praktycznie
    wszędzie tam, gdzie działa jakikolwiek dostęp do kont lokalnych."""
    code, out, err = _run(["net", "user"], timeout=15)
    out = out or ""
    if code != 0 or not out.strip():
        _log_error("list_local_users:net_user", f"code={code} err={err!r} out={out!r}")
        return []
    names = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("-") or line.lower().startswith(
                ("user accounts", "the command completed", "aliasy dla", "polecenie")):
            continue
        parts = [p for p in line.split("  ") if p.strip()]
        names.extend(p.strip() for p in parts if p.strip())

    if not names:
        return []

    code, out, err = _run(
        ["wmic", "useraccount", "where", "localaccount='true'",
         "get", "name,sid,disabled", "/format:csv"],
        timeout=15,
    )
    sid_map, disabled_map = {}, {}
    if code == 0 and out.strip():
        for line in out.strip().splitlines()[1:]:
            cols = line.strip().split(",")
            if len(cols) >= 4:
                _node, disabled, name, sid = cols[0], cols[1], cols[2], cols[3]
                sid_map[name] = sid
                disabled_map[name] = disabled.strip().lower() == "true"
    else:
        _log_error("list_local_users:net_wmic_sid", f"code={code} err={err!r} out={out!r}")

    return [{"Name": n, "SID": sid_map.get(n, ""), "Enabled": not disabled_map.get(n, False)}
            for n in names]


def _list_local_users_raw() -> list:
    """Same konta (bez informacji o adminie). Próbuje kilku metod po kolei
    (WinAPI -> Get-LocalUser -> CIM/WMI -> net user), bo na niektórych
    systemach (polityki grupowe, konta Microsoft zamiast lokalnych,
    PowerShell odpalany w tle bez konsoli) część metod potrafi po cichu
    zwrócić pustkę mimo że konta realnie istnieją."""
    for fn in (_list_local_users_via_winapi,
               _list_local_users_via_getlocaluser,
               _list_local_users_via_cim,
               _list_local_users_via_net):
        data = fn()
        if data:
            return data
    return []


def _list_admin_sids() -> set:
    """SID-y kont będących w grupie Administratorzy. Najpierw przez WinAPI
    (niezawodne, nie zależy od PowerShella), z fallbackiem na
    Get-LocalGroupMember (który potrafi rzucić wyjątkiem - znany bug
    PowerShella - jeśli grupa zawiera choć jeden SID, którego nie da się
    zresolvować do konta)."""
    group_name = _find_admin_group_name()
    sids = _list_admin_sids_via_winapi(group_name)
    if sids:
        return sids

    ps_group = group_name or "Administrators"
    script = (
        f"Get-LocalGroupMember -Group '{ps_group}' -ErrorAction Stop "
        "| Select-Object -ExpandProperty SID "
        "| ForEach-Object { $_.Value } "
        "| ConvertTo-Json -Compress"
    )
    code, out, err = _run_powershell(script)
    out = out or ""
    if code != 0 or not out.strip():
        _log_error("list_admin_sids", f"code={code} err={err!r} out={out!r}")
        return set()
    try:
        data = json.loads(out)
    except Exception as e:
        _log_error("list_admin_sids:json", f"{e}: out={out!r}")
        return set()
    if isinstance(data, str):
        data = [data]
    return set(data)


def _linux_has_sudo(username: str) -> bool:
    """Czy konto może używać sudo, także gdy nie jest w grupie wheel/sudo.

    Samo sprawdzanie grup nie wystarcza: na Archu często uprawnienia są
    nadane wpisem w /etc/sudoers.d (np. NOPASSWD dla jednego konta), a konto
    nie należy wtedy do żadnej grupy administracyjnej. Takie konto nadal
    może wyłączyć kontrolę rodzicielską, więc nie może być dzieckiem.

    `sudo -n` nie pyta o hasło i nie blokuje kreatora. Gdy proces nie ma
    prawa odczytać reguł innego konta, zostaje wcześniejsze sprawdzenie
    grup - nie zgadujemy uprawnień na podstawie nieudanego zapytania.
    """
    import shutil
    sudo = shutil.which("sudo")
    if not sudo:
        return False
    try:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        proc = subprocess.run(
            [sudo, "-n", "-l", "-U", username],
            capture_output=True, text=True, timeout=8, env=env,
        )
    except Exception:
        return False
    out = ((proc.stdout or "") + (proc.stderr or "")).lower()
    if proc.returncode != 0:
        return False
    if "not allowed" in out or "nie jest dozwolone" in out:
        return False
    return ("may run" in out or "(all)" in out or "nopasswd" in out)


def list_local_users() -> list:
    """Zwraca listę lokalnych kont Windows:
    [{"username": str, "sid": str, "is_admin": bool, "disabled": bool}, ...]
    Pomija konta systemowe/usługowe, które nie mają sensu jako rodzic/dziecko.
    """
    if not _IS_WINDOWS:
        # Arch Linux: konta z /etc/passwd (UID >= 1000), bez kont usługowych.
        import pwd
        import grp
        admin_gids = set()
        for _group in ("wheel", "sudo", "admin"):
            try:
                admin_gids.add(grp.getgrnam(_group).gr_gid)
            except Exception:
                pass
        result = []
        try:
            entries = pwd.getpwall()
        except Exception:
            entries = []
        for pw in entries:
            if pw.pw_uid < 1000 or pw.pw_uid >= 60000:
                continue
            if "nologin" in (pw.pw_shell or "") or "false" in (pw.pw_shell or ""):
                continue
            try:
                gids = set(os.getgrouplist(pw.pw_name, pw.pw_gid))
            except Exception:
                gids = {pw.pw_gid}
            group_admin = bool(pw.pw_uid == 0 or 0 in gids or (gids & admin_gids))
            result.append({
                "username": pw.pw_name,
                "sid": f"linux-{pw.pw_uid}",
                "is_admin": bool(group_admin or _linux_has_sudo(pw.pw_name)),
                "disabled": False,
            })
        return result

    data = _list_local_users_raw()
    if not data:
        return []

    admins = _list_admin_sids()

    ignore = {"defaultaccount", "guest", "wdagutilityaccount", "administrator"}
    result = []
    dropped = []
    for u in data:
        name = u.get("Name", "")
        if not name or name.lower() in ignore:
            dropped.append(f"{name!r} (ignorowane wbudowane konto)")
            continue
        if not u.get("Enabled", True):
            dropped.append(f"{name!r} (Enabled=False)")
            continue
        sid = u.get("SID", {})
        sid_value = sid.get("Value", "") if isinstance(sid, dict) else str(sid or "")
        result.append({
            "username": name,
            "sid": sid_value,
            "is_admin": sid_value in admins,
            "disabled": not bool(u.get("Enabled", True)),
        })

    if not result:
        _log_error(
            "list_local_users:all_filtered_out",
            f"raw_count={len(data)} raw={data!r} dropped={dropped!r}",
        )
    return result


def is_user_admin(username: str) -> bool:
    for u in list_local_users():
        if u["username"].lower() == username.lower():
            return u["is_admin"]
    return False


def remove_admin_rights(username: str) -> tuple:
    """Usuwa konto z grup administracyjnych - wymagane dla kont dzieci.
    Zwraca (ok: bool, message: str)."""
    if not _IS_WINDOWS:
        # Linux: usuwamy z wheel/sudo/admin przez pkexec (jednorazowe
        # pytanie o hasło administratora w oknie polkit). Nie używamy
        # powłoki - nazwa konta jest najpierw sprawdzana z /etc/passwd,
        # więc nie da się wstrzyknąć polecenia przez nazwę użytkownika.
        import pwd
        import grp
        import shutil
        try:
            pwd.getpwnam(username)
        except KeyError:
            return False, "Nie ma takiego konta"
        if not shutil.which("pkexec"):
            return False, "Brak pkexec (polkit). Zainstaluj polkit i spróbuj ponownie."
        removed, failed = [], []
        for group in ("wheel", "sudo", "admin"):
            try:
                group_info = grp.getgrnam(group)
            except KeyError:
                continue
            # Nie uruchamiaj polkit dla grupy, do której konto nie należy:
            # dla konta z sudo tylko przez sudoers nie ma czego usuwać,
            # a zbędne okno hasła sugerowałoby, że coś się zmieniło.
            if username not in group_info.gr_mem:
                continue
            try:
                proc = subprocess.run(
                    ["pkexec", "gpasswd", "-d", username, group],
                    capture_output=True, text=True, timeout=120,
                )
            except Exception as e:
                failed.append(f"{group}: {e}")
                continue
            out = ((proc.stderr or "") + (proc.stdout or "")).strip()
            if proc.returncode == 0:
                removed.append(group)
            elif "not a member" in out.lower() or "nie jest członkiem" in out.lower():
                continue
            else:
                failed.append(f"{group}: {out or proc.returncode}")
        if failed:
            return False, "; ".join(failed)
        if _linux_has_sudo(username):
            try:
                import lang
                return False, lang.t("err_admin_sudoers")
            except Exception:
                return False, (
                    "Konto nadal może używać sudo przez /etc/sudoers lub "
                    "/etc/sudoers.d. Usuń jego wpis poleceniem „sudo visudo” "
                    "i spróbuj ponownie."
                )
        return True, ("Usunięto z: " + ", ".join(removed)) if removed else "Konto nie należało do grup administracyjnych"

    script = f"Remove-LocalGroupMember -Group 'Administrators' -Member '{username}' -ErrorAction Stop"
    code, out, err = _run_powershell(script)
    if code == 0:
        return True, "OK"
    return False, (err or out or "Nieznany błąd").strip()


def _current_session_id():
    """ID sesji Windows, na której działa TA instancja aplikacji, albo
    None jeśli nie da się go odczytać."""
    if not _IS_WINDOWS or _kernel32 is None:
        return None
    try:
        pid = _kernel32.GetCurrentProcessId()
        session_id = wintypes.DWORD(0)
        ok = _kernel32.ProcessIdToSessionId(pid, ctypes.byref(session_id))
        if not ok:
            return None
        return session_id.value
    except Exception as e:
        _log_error("current_session_id", str(e))
        return None


def _query_own_connect_state():
    """Odczytuje WTSConnectState własnej sesji przez
    WTSQuerySessionInformationW - zwraca jedną z wartości
    _WTS_CONNECT_STATE_CLASS (int), albo None jeśli się nie uda.

    To jest ROZSTRZYGAJĄCE, bezpośrednie źródło prawdy o tym, czy sesja
    jest fizycznie aktywna: przy Szybkim przełączaniu użytkowników sesja,
    z której użytkownik został "odłączony" (przełączył się na inne konto),
    ma stan WTSDisconnected - niezależnie od WTSGetActiveConsoleSessionId,
    które w pewnych konfiguracjach (pulpit zdalny, niektóre wersje Windows)
    potrafiło dawać niejednoznaczne wyniki i przez to NIE zatrzymywało
    naliczania czasu na koncie, które w danej chwili nie jest realnie
    używane."""
    if not _IS_WINDOWS or _wtsapi32 is None:
        return None
    session_id = _current_session_id()
    if session_id is None:
        return None
    buf = ctypes.c_void_p()
    bytes_returned = wintypes.DWORD(0)
    try:
        ok = _wtsapi32.WTSQuerySessionInformationW(
            _WTS_CURRENT_SERVER_HANDLE, session_id,
            _WTS_CONNECT_STATE_INFO_CLASS,
            ctypes.byref(buf), ctypes.byref(bytes_returned))
        if not ok or not buf.value:
            return None
        state = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int)).contents.value
        return state
    except Exception as e:
        _log_error("query_own_connect_state", str(e))
        return None
    finally:
        if buf.value:
            _wtsapi32.WTSFreeMemory(buf)


def _linux_session_active() -> bool:
    """Czy sesja graficzna tego procesu jest aktywna (foreground).

    Bez tego przy Szybkim przełączaniu użytkowników na Linuksie działały
    równocześnie instancje obu kont i obie naliczały czas. loginctl ma
    właściwość Active=yes tylko dla sesji wyświetlanej na konsoli.
    Gdy nie da się jej ustalić (brak systemd/loginctl), zachowujemy stare
    zachowanie (True), żeby nie zablokować aplikacji na Artix/OpenRC."""
    import shutil
    if not shutil.which("loginctl"):
        return True
    sid = os.environ.get("XDG_SESSION_ID") or ""
    sid_known_inactive = False
    try:
        if sid:
            proc = subprocess.run(
                ["loginctl", "show-session", sid, "-p", "Active", "--value"],
                capture_output=True, text=True, timeout=5,
            )
            if proc.returncode == 0:
                value = (proc.stdout or "").strip().lower()
                if value == "yes":
                    return True
                if value == "no":
                    # To może być sesja SSH/terminala, a nie sesja graficzna.
                    # Sprawdź jeszcze wszystkie sesje tego użytkownika.
                    sid_known_inactive = True
        user = get_current_username()
        proc = subprocess.run(
            ["loginctl", "list-sessions", "--no-legend"],
            capture_output=True, text=True, timeout=5,
        )
        if proc.returncode == 0:
            known_sessions = False
            for line in (proc.stdout or "").splitlines():
                parts = line.split()
                # loginctl list-sessions: ID USER SEAT TTY ... - użytkownik
                # jest w drugiej kolumnie, nie w trzeciej (trzecia to seat).
                if len(parts) >= 2 and parts[1] == user:
                    known_sessions = True
                    p2 = subprocess.run(
                        ["loginctl", "show-session", parts[0], "-p", "Active", "--value"],
                        capture_output=True, text=True, timeout=5,
                    )
                    if p2.returncode == 0 and (p2.stdout or "").strip().lower() == "yes":
                        return True
            if known_sessions or sid_known_inactive:
                return False
    except Exception as e:
        _log_error("linux_session_active", str(e))
    return True


def is_session_active() -> bool:
    """True, jeśli sesja Windows, na której działa TA instancja aplikacji,
    jest aktualnie fizycznie aktywna - czyli ten profil jest faktycznie
    "włączony" (widoczny na ekranie/klawiaturze), a nie działa tylko w tle
    jako odłączona sesja.

    Naprawia błąd, w którym przy Szybkim przełączaniu użytkowników (Windows
    "Fast User Switching") każdy zalogowany profil (dziecko lub rodzic) miał
    własną, autostartowaną instancję aplikacji, i WSZYSTKIE liczyły
    upływający czas równolegle - nawet te, na których w danej chwili nikt
    fizycznie nie siedzi (np. przełączenie się na konto rodzica zjadało
    jednocześnie czas obu dzieci w tle). Dzięki temu sprawdzeniu
    timer_engine nalicza czas tylko na profilu, który jest naprawdę aktywny
    na ekranie.

    Metoda #1 (rozstrzygająca): WTSQuerySessionInformationW(WTSConnectState)
    dla własnej sesji - jeśli stan to WTSActive, sesja jest na pewno
    aktywna; jeśli to WTSDisconnected/inny, na pewno NIE jest.
    Metoda #2 (zapasowa, gdy #1 się nie uda): porównanie ID aktywnej sesji
    konsoli (WTSGetActiveConsoleSessionId) z ID sesji własnego procesu.
    Poza Windows oraz gdy żadna z metod się nie powiedzie, zwraca True
    (zakładamy aktywną, żeby nie blokować normalnego działania np. w
    środowisku deweloperskim)."""
    if not _IS_WINDOWS:
        return _linux_session_active()
    if _kernel32 is None:
        return True

    state = _query_own_connect_state()
    if state is not None:
        return state == _WTS_ACTIVE

    try:
        active_session = _kernel32.WTSGetActiveConsoleSessionId()
        # 0xFFFFFFFF oznacza brak aktywnej sesji konsoli (np. praca tylko
        # przez pulpit zdalny bez fizycznej konsoli) - w takim wypadku nie
        # da się wiarygodnie porównać, więc zakładamy aktywną.
        if active_session in (0xFFFFFFFF, None):
            return True

        current_session = _current_session_id()
        if current_session is None:
            return True

        return active_session == current_session
    except Exception as e:
        _log_error("is_session_active", str(e))
        return True


def _query_own_session_string(info_class: int) -> str | None:
    """Odczytuje string własnej sesji Windows (np. WTSUserName).

    Zwraca:
      * napis (także pusty) - zapytanie się udało,
      * None - ODCZYT SIĘ NIE UDAŁ (nie wiadomo, czy ktoś jest zalogowany).

    Rozróżnienie jest krytyczne: nieudany odczyt WTS wyglądałby jak "nikt
    nie jest zalogowany" i mógłby zatrzymać licznik NA STAŁE.
    """
    if not _IS_WINDOWS or _wtsapi32 is None:
        return None
    session_id = _current_session_id()
    if session_id is None:
        return None
    buf = ctypes.c_void_p()
    bytes_returned = wintypes.DWORD(0)
    try:
        ok = _wtsapi32.WTSQuerySessionInformationW(
            _WTS_CURRENT_SERVER_HANDLE, session_id, info_class,
            ctypes.byref(buf), ctypes.byref(bytes_returned))
        if not ok or not buf.value:
            return None
        return (ctypes.wstring_at(buf.value) or "").strip()
    except Exception as e:
        _log_error("query_own_session_string", str(e))
        return None
    finally:
        if buf.value:
            _wtsapi32.WTSFreeMemory(buf)


def current_session_username() -> str:
    """Nazwa konta zalogowanego w TEJ sesji Windows ("" na ekranie
    logowania). Pusty napis oznacza też nieudany odczyt - do rozstrzygania
    "czy ktoś jest zalogowany" służy is_user_logged_on(), które odróżnia
    błąd od pustej nazwy."""
    name = _query_own_session_string(_WTS_USERNAME_INFO_CLASS)
    return name if name is not None else ""


def is_user_logged_on() -> bool:
    """True tylko wtedy, gdy w TEJ sesji Windows jest zalogowany człowiek
    (konto), a nie sam ekran logowania.

    NAPRAWA: aplikacja startuje razem z systemem, więc działa JESZCZE na
    ekranie logowania. Sesja konsoli ma wtedy stan WTSActive (dlatego
    is_session_active() zwraca True), ale WTSUserName jest puste - nikt nie
    jest zalogowany. Wcześniej licznik naliczał wtedy czas dziecka (i go
    rozliczał), zanim dziecko zdążyło się zalogować. Teraz timer stoi do
    zalogowania; sama aplikacja uruchamia się normalnie.

    Gdy nie da się odczytać nazwy konta (np. poza Windows, błąd WTS) -
    zakładamy zalogowanie, żeby nie zablokować normalnego działania.
    """
    if not _IS_WINDOWS or _wtsapi32 is None:
        return True
    username = _query_own_session_string(_WTS_USERNAME_INFO_CLASS)
    if username is None:
        # NAPRAWA: nieudany odczyt WTS (brak usługi, błąd, uprawnienia) NIE
        # może być traktowany jak "nikt nie jest zalogowany" - wtedy licznik
        # stanąłby na stałe. Przy niepewnym wyniku zakładamy zalogowanie
        # (fail-open) i logujemy to raz, żeby dało się to zauważyć.
        global _logon_query_failed_logged
        if not _logon_query_failed_logged:
            _logon_query_failed_logged = True
            _log_error(
                "is_user_logged_on",
                "nie udało się odczytać WTSUserName - zakładam zalogowanie "
                "(licznik działa; sprawdź app_debug.log, jeśli to powtarzalne)",
            )
        return True
    if not username:
        return False
    own_sid = get_current_sid() or ""
    try:
        session_sid = _lookup_sid(username)
    except Exception:
        session_sid = ""
    # Porównujemy tylko prawdziwe SID-y kont (S-1-5-21-...) - fallback z
    # app_data.json albo brak SID-u sesji nie może zablokować licznika.
    if own_sid.startswith("S-1-5-21-") and session_sid.startswith("S-1-5-21-"):
        return own_sid == session_sid
    return True
