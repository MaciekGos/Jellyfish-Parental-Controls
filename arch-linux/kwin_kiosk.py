"""kwin_kiosk.py - sprawia, że okno blokady/pauzy jest BLOKADĄ, nie oknem.

Problem (KDE, zwłaszcza Wayland/XWayland): Tk nie umie ustawić okna ponad
wszystkim tak, jak robi to pełnoekranowa gra. Efekt był taki, że ekran
blokady i ekran pauzy wyglądały jak zwykłe okna - z ramką, w pasku zadań,
na liście Alt+Tab, czasem POD innym oknem, bo kompozytor nie oddał im fokusu
(ochrona przed „kradzieżą fokusu”).

Rozwiązanie ma dwie warstwy:

1. Właściwości okna X11/XWayland ustawiane przez Tk: typ `splash` (bez ramki,
   zwykle poza paskiem zadań), `-fullscreen`, `-topmost`.
2. Skrypt KWin (D-Bus `org.kde.KWin.Scripting`): dla okna o naszym captionie
   ustawia `skipTaskbar`, `skipSwitcher`, `skipPager`, `noBorder`,
   `keepAbove`, pełny ekran i aktywuje je. To jest to samo, co robią gry i
   ekrany blokady - bez roota i bez podmieniania konfiguracji użytkownika.

Skrypt ładujemy RAZ i później tylko go uruchamiamy (`Script.run()`), więc
kolejne blokady nie zaśmiecają KWin setkami skryptów.
"""

import glob
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

# Captiony okien - muszą być identyczne z `win.title()` w overlayach.
LOCK_CAPTION = "Jellyfish Lock"
PAUSE_CAPTION = "Jellyfish Pause"

_script_id = None
_script_lock = threading.Lock()
_probe_logged = False
_load_failures = 0
_last_load_attempt = 0.0
# Nazwa pluginu skryptu KWin. Musi być stała i NIEpusta: stara wersja
# ładowała skrypt z domyślną nazwą `""`, a KWin odmawia załadowania
# drugiego skryptu o tej samej nazwie (`loadScript` zwraca wtedy -1).
# Przed załadowaniem nowej wersji wyładowujemy więc zarówno stary skrypt
# `""` (dopasowujący okna po klasie procesu - łapał powiadomienia
# i robił z nich pełny ekran z animacją pulpitu), jak i własny plugin
# z poprzedniego uruchomienia aplikacji.
PLUGIN_NAME = "jellyfish-kiosk"

_SCRIPT = """
var JELLY_CAPTIONS = ["%(lock)s", "%(pause)s"];

// Dopasowanie WYŁĄCZNIE po dokładnym tytule okna. Wcześniej skrypt
// dopasowywał też klasę procesu, przez co łapał KAŻDE okno aplikacji -
// w tym okienka powiadomień o czasie. Dostawały wtedy pełny ekran,
// `keepAbove` i aktywację, a KWin animował przy tym cały pulpit
// (objaw: „powiadomienie robi animację całego ekranu”). Toasty są
// oknami override-redirect, więc nie potrzebują żadnej pomocy od
// menedżera okien i nie mogą być tutaj dotykane.
function jellyIsOurs(w) {
  if (!w || !w.caption) return false;
  var c = String(w.caption);
  for (var i = 0; i < JELLY_CAPTIONS.length; i++) {
    if (c === JELLY_CAPTIONS[i]) return true;
  }
  return false;
}

function jellyLockDown(w) {
  if (!w) return;
  // KWin 5/6 różnią się nazwami metod; ustawiamy cechy bezpośrednio, bo
  // działają w obu wersjach (a błąd jednej nie może przerwać reszty).
  try { w.skipTaskbar = true; } catch (e) {}
  try { w.skipSwitcher = true; } catch (e) {}
  try { w.skipPager = true; } catch (e) {}
  try { w.noBorder = true; } catch (e) {}
  try { w.keepAbove = true; } catch (e) {}
  try { w.minimized = false; } catch (e) {}
  try { w.setFullScreen(true); } catch (e) {}
  try {
    if (typeof workspace.activeWindow !== "undefined") workspace.activeWindow = w;
    else if (typeof workspace.activeClient !== "undefined") workspace.activeClient = w;
  } catch (e) {}
}

function jellyScan() {
  var wins = workspace.windowList ? workspace.windowList() : workspace.clientList();
  if (!wins) return;
  for (var j = 0; j < wins.length; j++) {
    if (jellyIsOurs(wins[j])) jellyLockDown(wins[j]);
  }
}

jellyScan();

// Skrypt jest uruchamiany wielokrotnie (każda blokada/pauza), więc
// podpinamy się do `windowAdded` tylko RAZ - inaczej każdy kolejny
// `Script.run()` dokładał kolejny handler i KWin wywoływał ich coraz więcej.
if (typeof JELLY_HOOKED === "undefined") {
  var JELLY_HOOKED = true;
  if (workspace.windowAdded && workspace.windowAdded.connect) {
    workspace.windowAdded.connect(function (w) {
      // Kompozytor zgłasza okno zanim dostanie tytuł - skanujemy całość
      // i dodatkowo reagujemy na ustawienie tytułu (Tk robi to tuż po
      // mapowaniu).
      jellyScan();
      try {
        if (w && w.captionChanged && w.captionChanged.connect) {
          w.captionChanged.connect(function () {
            if (jellyIsOurs(w)) jellyLockDown(w);
          });
        }
      } catch (e) {}
    });
  }
}
"""


# ---------------------------------------------------------------- sesja ----
def _wayland_sockets():
    """Czy w katalogu runtime użytkownika istnieje gniazdo Waylanda?

    `WAYLAND_DISPLAY` i `XDG_SESSION_TYPE` bywają nieobecne, gdy aplikacja
    startuje z autostartu, z jednostki systemd --user albo z Watchdoga z
    oczyszczonym środowiskiem. Wtedy wcześniejsza detekcja uznawała sesję
    Wayland za X11, okno blokady było `overrideredirect` (niezarządzane przez
    KWin), nie dostawało fokusu i wyglądało jak zwykłe okno, które można
    zostawić w tle. Gniazdo w /run/user/<uid>/ jest dowodem niezależnym od env.
    """
    uid = os.getuid()
    try:
        return bool(glob.glob(f"/run/user/{uid}/wayland-*"))
    except Exception:
        return False


def is_wayland_session():
    if sys.platform == "win32":
        return False
    xdg = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if xdg == "wayland":
        return True
    if xdg == "x11":
        return False
    if os.environ.get("WAYLAND_DISPLAY"):
        return True
    return _wayland_sockets()


def is_kde_session():
    """Czy pulpitem zarządza KDE (Plasma 5/6, X11 lub Wayland)?

    Wtedy mamy KWin i jego skrypty D-Bus, więc okno blokady może być zwykłym
    oknem zarządzanym (dostaje fokus) z wymuszonymi cechami: bez ramki, poza
    paskiem zadań i Alt+Tabem, zawsze na wierzchu. To jedyny wariant, który
    naprawdę wygląda jak blokada, a nie jak „okno z blokadą”.
    """
    if sys.platform == "win32":
        return False
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP", "") or "").upper()
    if "KDE" in desktop or "PLASMA" in desktop:
        return True
    if (os.environ.get("KDE_FULL_SESSION", "") or "").strip():
        return True
    return bool(_which("kwin_wayland") or _which("kwin_x11"))


def session_probe():
    """Krótki opis sesji do logu - bez tego nie da się zdalnie ustalić,
    dlaczego blokada zachowuje się jak okno."""
    return {
        "xdg_session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "display": os.environ.get("DISPLAY", ""),
        "xdg_current_desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
        "kde_full_session": os.environ.get("KDE_FULL_SESSION", ""),
        "wayland_socket": _wayland_sockets(),
        "resolved": "wayland" if is_wayland_session() else "x11",
        "kde_session": is_kde_session(),
        "kwin": os.path.exists("/usr/bin/kwin_wayland") or os.path.exists("/usr/bin/kwin_x11"),
        "gdbus": bool(_which("gdbus")),
        "qdbus": bool(_which("qdbus6") or _which("qdbus")),
    }


def log_session_once():
    global _probe_logged
    if _probe_logged or sys.platform == "win32":
        return
    _probe_logged = True
    try:
        import debug_log
        debug_log.log("kiosk.session", detail=str(session_probe()))
    except Exception:
        pass


def _which(name):
    for directory in (os.environ.get("PATH") or "").split(os.pathsep):
        path = os.path.join(directory, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


# --------------------------------------------------------------- D-Bus ----
def _gdbus(*args, timeout=3):
    exe = _which("gdbus")
    if not exe:
        return ""
    try:
        result = subprocess.run(
            [exe, "call", "--session", "--dest", "org.kde.KWin"] + list(args),
            timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True,
        )
    except Exception:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout or ""


def _dbus_kwin(object_path, method, *args):
    """Wywołanie D-Bus do KWin - gdbus, a gdy go brak, qdbus6/qdbus.

    `gdbus` jest w glib2, ale nie musi być zainstalowany. qdbus (Qt) jest
    zawsze na KDE. Bez tego fallbacku cała warstwa „to blokada, nie okno”
    kończyła się cicho: `kiosk.apply ok: False` i zwykłe okno z ramką.
    """
    out = _gdbus("--object-path", object_path, "--method", method, *args)
    if out:
        return out
    for name in ("qdbus6", "qdbus"):
        exe = _which(name)
        if not exe:
            continue
        try:
            result = subprocess.run(
                [exe, "org.kde.KWin", object_path, method] + list(args),
                timeout=4, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
        except Exception:
            continue
        if result.returncode != 0:
            continue
        # qdbus nie wypisuje nic dla metod `void` - sam sukces wystarcza.
        return (result.stdout or "").strip() or "ok"
    return ""


def _script_path():
    """Ścieżka pliku skryptu KWin - w katalogu TYLKO tego użytkownika.

    Wcześniej plik leżał w `/tmp/jellyfish-kwin-kiosk.js`, gdzie dowolne
    inne konto mogło go podmienić (a KWin wykonałby taki skrypt z
    uprawnieniami sesji). `XDG_RUNTIME_DIR` (`/run/user/<uid>`, 0700) jest
    per-user i istnieje w każdej sesji graficznej.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    if not runtime or not os.path.isdir(runtime):
        runtime = os.path.join(tempfile.gettempdir(),
                               f"jellyfishpc-{os.getuid()}")
        try:
            os.makedirs(runtime, mode=0o700, exist_ok=True)
        except Exception:
            pass
    return os.path.join(runtime, "jellyfish-kwin-kiosk.js")


def _write_script():
    script = _SCRIPT % {"lock": LOCK_CAPTION, "pause": PAUSE_CAPTION}
    path = _script_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(script)
        return path
    except Exception:
        return ""


def _parse_script_ref(out):
    """Wyciąga numer skryptu z odpowiedzi `loadScript`.

    KWin 5 zwraca `(1,)`, KWin 6 potrafi zwrócić ścieżkę obiektu
    `(objectpath /Scripting/Script1,)` - obsługujemy oba warianty.
    """
    if not out:
        return None
    match = re.search(r"/Scripting/Script(\d+)", out)
    if match:
        return match.group(1)
    match = re.search(r"\((\d+),?\)", out)
    if match:
        return match.group(1)
    match = re.search(r"\(uint32 (\d+),?\)", out)
    if match:
        return match.group(1)
    # qdbus wypisuje samą liczbę (`1`).
    match = re.search(r"^\s*(\d+)\s*$", out.strip())
    if match:
        return match.group(1)
    return None


def _unload_kwin_script(name):
    """Wyładowuje skrypt KWin o podanej nazwie pluginu.

    `unloadScript` zwraca bool; dla nieistniejącego skryptu KWin zwraca
    False (albo pustą odpowiedź z qdbus). Traktujemy to jako sukces
    „nie ma czego wyładować”. Zwraca True tylko wtedy, gdy naprawdę coś
    wyładowano (przydatne do logu migracji ze starej wersji).
    """
    out = _dbus_kwin("/Scripting",
                     "org.kde.kwin.Scripting.unloadScript", name)
    return out.strip().lower() in ("true", "(true,)", "1")


def _load_script():
    """Ładuje skrypt raz i zwraca jego id (albo None).

    Nieudane ładowanie jest cache'owane: bez tego każde z kilku ponowień
    `enforce_async` uruchamiało gdbus/qdbus od nowa (kilka procesów na
    każdą blokadę), a na systemie bez KWin kończyło się wyłącznie
    timeoutami.

    Przed załadowaniem wyładowujemy poprzednie wersje skryptu - KWin
    trzyma je w pamięci niezależnie od naszego procesu, więc po aktualizacji
    aplikacji nadal działałby stary kod (dopasowanie po WM_CLASS, które
    łapało okienka powiadomień i wywoływało animację całego pulpitu).
    """
    global _script_id, _load_failures, _last_load_attempt
    if _script_id is not None:
        return _script_id
    now = time.monotonic()
    if _load_failures >= 3 and now - _last_load_attempt < 120:
        return None
    _last_load_attempt = now
    path = _write_script()
    if not path:
        _load_failures += 1
        return None
    try:
        if _unload_kwin_script(""):
            _log("kiosk.legacy_script_unloaded")
        _unload_kwin_script(PLUGIN_NAME)
    except Exception:
        pass
    # Nazwa pluginu jest podawana JAWNIE (drugi argument) - wtedy wiemy,
    # którą wersję skryptu wyładować przy następnym ładowaniu.
    out = _dbus_kwin("/Scripting",
                     "org.kde.kwin.Scripting.loadScript", path, PLUGIN_NAME)
    _script_id = _parse_script_ref(out)
    if _script_id is None:
        # `unloadScript` kasuje obiekt z opóźnieniem (`deleteLater`), więc
        # tuż po nim `loadScript` o tej samej nazwie potrafi jeszcze zwrócić
        # -1 („już załadowany”). Jedna ponowna próba za chwilę.
        try:
            time.sleep(0.25)
        except Exception:
            pass
        _unload_kwin_script(PLUGIN_NAME)
        out = _dbus_kwin("/Scripting",
                         "org.kde.kwin.Scripting.loadScript",
                         path, PLUGIN_NAME)
        _script_id = _parse_script_ref(out)
    if _script_id is None:
        _load_failures += 1
        _log("kiosk.load_script_failed", out[:300] or "brak odpowiedzi D-Bus")
    return _script_id


def cleanup_legacy_async():
    """Wyładowuje z KWin skrypty starszych wersji aplikacji (w tle).

    Stary skrypt dopasowywał okna po `resourceClass` i obejmował także
    okienka powiadomień (pełny ekran + aktywacja = animacja całego
    pulpitu). KWin pamięta załadowane skrypty nawet po aktualizacji plików
    i restarcie aplikacji, więc czyścimy je już przy starcie - bez
    czekania na pierwszą blokadę/pauzę.
    """
    if sys.platform == "win32":
        return

    def _run():
        try:
            if not is_kde_session():
                return
            if _unload_kwin_script(""):
                _log("kiosk.legacy_script_unloaded")
            _unload_kwin_script(PLUGIN_NAME)
        except Exception:
            pass

    try:
        threading.Thread(target=_run, daemon=True,
                         name="KWinKioskCleanup").start()
    except Exception:
        pass


def _log(context, detail=None):
    try:
        import debug_log
        debug_log.log(context, detail=None if detail is None else str(detail))
    except Exception:
        pass


# ------------------------------------------------------------ Wayfire IPC ---
# FlowOS/Wayfire nie ma KWin ani D-Bus `org.kde.KWin.Scripting`. Ma za to
# plugin ipc-rules z metodami `window-rules/list-views`,
# `window-rules/focus-view` i `window-rules/view-info`. Dzięki nim możemy
# sprawdzić, czy kompozytor FAKTYCZNIE zmapował i aktywował nasze okno (samo
# `win.focus_displayof()` w Tk jest tylko wewnętrznym stanem Tk i zwraca
# wartość nawet wtedy, gdy Wayfire nie oddał fokusu ani nie skomponował okna).
def _wayfire_socket():
    if sys.platform == "win32":
        return None
    path = (os.environ.get("WAYFIRE_SOCKET") or "").strip()
    if path and os.path.exists(path):
        return path
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ("/run/user/%d" % os.getuid())
    for pattern in ("wayfire*.socket", "wayfire-*.socket"):
        try:
            matches = sorted(glob.glob(os.path.join(runtime, pattern)))
        except Exception:
            matches = []
        if matches:
            return matches[0]
    return None


def is_wayfire_session():
    return bool(_wayfire_socket())


def _wayfire_call(sock_path, method, data=None, timeout=1.0):
    """Wywołanie metody Wayfire IPC (4 bajty długości LE + JSON)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)

        def _read_exact(n):
            buf = b""
            while len(buf) < n:
                chunk = s.recv(n - len(buf))
                if not chunk:
                    raise EOFError("wayfire IPC: koniec strumienia")
                buf += chunk
            return buf

        payload = json.dumps({"method": method,
                              "data": data or {}}).encode("utf-8")
        s.sendall(struct.pack("<I", len(payload)) + payload)
        size = struct.unpack("<I", _read_exact(4))[0]
        if size > 16 * 1024 * 1024:
            raise ValueError("wayfire IPC: zbyt duża odpowiedź")
        return json.loads(_read_exact(size).decode("utf-8", "replace"))
    finally:
        try:
            s.close()
        except Exception:
            pass


def wayfire_view_state(caption):
    """Stan widoku o dokładnym tytule w Wayfire (albo None gdy brak).

    Zwraca dict: id, mapped, activated, fullscreen. `mapped=False` przy
    istniejącym widoku oznacza, że kompozytor go jeszcze nie skomponował
    (nie widać okna) - dokładnie ten stan dawał „niewidoczną blokadę”.
    """
    sock = _wayfire_socket()
    if not sock:
        return None
    try:
        resp = _wayfire_call(sock, "window-rules/list-views")
    except Exception:
        return None
    if not isinstance(resp, list):
        return None
    matches = [v for v in resp
               if isinstance(v, dict) and v.get("title") == caption]
    if not matches:
        return None
    try:
        view = max(matches, key=lambda v: int(v.get("id") or 0))
    except Exception:
        view = matches[-1]
    return {
        "id": view.get("id"),
        "mapped": bool(view.get("mapped")),
        "activated": bool(view.get("activated")),
        "fullscreen": bool(view.get("fullscreen")),
    }


def wayfire_focus_id(view_id):
    """Prosi Wayfire o aktywację widoku o podanym id."""
    sock = _wayfire_socket()
    if not sock:
        return False
    try:
        res = _wayfire_call(sock, "window-rules/focus-view",
                            {"id": int(view_id)})
    except Exception:
        return False
    return not (isinstance(res, dict) and res.get("error"))


def wayfire_activate(caption):
    """Prosi Wayfire o aktywację widoku o dokładnym tytule."""
    state = wayfire_view_state(caption)
    if not state or not state.get("mapped"):
        return False
    return wayfire_focus_id(state["id"])


def apply_lock_flags():
    """Nakłada na okna Jellyfish cechy prawdziwej blokady. Bezpieczne:
    brak KDE/KWin kończy się cichym `False` bez wyjątku i bez opóźnień."""
    if sys.platform == "win32":
        return False
    with _script_lock:
        script_id = _load_script()
        if script_id is not None:
            out = _dbus_kwin(f"/Scripting/Script{script_id}",
                             "org.kde.kwin.Script.run")
            if out:
                return True
        # Fallback: KWin 5 albo starszy format - ładuj i uruchom wszystko.
        out = _dbus_kwin("/Scripting", "org.kde.kwin.Scripting.start")
        return bool(out)


def apply_lock_flags_async(done=None):
    def _run():
        try:
            ok = apply_lock_flags()
        except Exception:
            ok = False
        if done is not None:
            try:
                done(ok)
            except Exception:
                pass
    threading.Thread(target=_run, daemon=True, name="KWinKiosk").start()


def activate(caption=None):
    """Aktywuje okno blokady/pauzy (KWin albo Wayfire). Używane, gdy fokus
    ucieknie.

    Na KDE korzysta z tego samego skryptu co `apply_lock_flags` - jedno
    ładowanie skryptu na cały proces. Na Wayfire (FlowOS) KWin nie istnieje,
    więc prosimy kompozytor o aktywację widoku o podanym tytule przez IPC
    `window-rules/focus-view`. `caption` jest informacją dla wołającego
    (skrypt KWin obsługuje oba tytuły niezależnie od kolejności wywołań).
    """
    if is_wayfire_session() and not is_kde_session():
        try:
            if wayfire_activate(caption or LOCK_CAPTION):
                return True
        except Exception:
            pass
    return apply_lock_flags()


# ---------------------------------------------------- okno blokady/pauzy ----
def prepare_window(win, caption, geometry, win32=False):
    """Ustawia okno tak, żeby było blokadą, a nie „oknem z blokadą”.

    X11: `overrideredirect` (poza menedżerem okien - brak ramki, brak wpisu
    w pasku zadań, brak Alt+F4). Wayland/XWayland: zwykłe okno zarządzane
    (tylko takie dostaje fokus klawiatury) w pełnym ekranie, dodatkowo typ
    `splash` (bez ramki/poza paskiem) i skrypt KWin, który wymusza
    `skipTaskbar`/`skipSwitcher`/`keepAbove` i aktywację.

    Zwraca słownik z informacją o trybie (przydatne do logu i dalszej
    obsługi fokusu).
    """
    log_session_once()
    wayland = False
    try:
        win.title(caption)
    except Exception:
        pass
    try:
        win.geometry(geometry)
        # Zapamiętane dla ewentualnego przemapowania okna (Wayfire potrafi
        # nie zmapować widoku po szybkim restarcie - patrz enforce_async).
        win._jellyfish_geometry = geometry
    except Exception:
        pass

    if win32:
        # Windows: zachowanie 1:1 jak dotychczas - okno bez ramki
        # (`overrideredirect`) i zawsze na wierzchu.
        try:
            win.overrideredirect(True)
        except Exception:
            pass
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        return {"wayland": False, "win32": True}

    wayland = is_wayland_session()
    kde = is_kde_session()
    managed = bool(wayland or kde)
    try:
        if managed:
            win.overrideredirect(False)
            try:
                # Typ `splash`: kompozytor nie dorysowuje ramki i zwykle nie
                # pokazuje okna w pasku zadań ani na liście Alt+Tab.
                win.attributes("-type", "splash")
            except Exception:
                pass
            win.attributes("-fullscreen", True)
        else:
            win.overrideredirect(True)
        win.attributes("-topmost", True)
    except Exception:
        pass
    if kde:
        def _on_flags(ok):
            if ok:
                return
            # KWin nie przyjął skryptu (starsza wersja, brak D-Bus, inny
            # kompozytor). Na X11 mamy jeszcze starą, niezawodną drogę:
            # okno poza menedżerem okien, bez ramki i wpisu w pasku.
            _log("kiosk.apply_failed", {"caption": caption,
                                        "wayland": bool(wayland)})
            if wayland:
                return
            try:
                win.after(0, lambda: win.overrideredirect(True))
            except Exception:
                pass
        apply_lock_flags_async(_on_flags)
    return {"wayland": wayland, "kde": kde, "managed": managed, "win32": False}


def _enforce_wayfire(win, caption):
    """Dopilnowuje, żeby Wayfire naprawdę zmapował i aktywował okno.

    Na Wayfire (FlowOS) okno XWayland po szybkim restarcie aplikacji może
    zostać zarejestrowane jako widok, ale pozostać `mapped=false` (kompozytor
    trzyma stary widok dla tego samego XID). Wtedy okno istnieje w X, ale
    nie jest rysowane ani aktywne - użytkownik widzi pulpit zamiast blokady.
    `win.focus_displayof()` w Tk tego nie wykrywa, bo zwraca wewnętrzny stan
    Tk. Tutaj pytamy kompozytor (`window-rules/list-views`) i w razie
    potrzeby aktywujemy widok (`window-rules/focus-view`) albo przemapowujemy
    okno (`withdraw`+`deiconify`) i przywracamy mu pełny ekran.
    """
    state = {"remaps": 0, "focus_requests": 0, "last_log": None}

    def _alive():
        try:
            return bool(win.winfo_exists())
        except Exception:
            return False

    def _log_state(tag, st):
        key = (tag, None if st is None else
               (st.get("mapped"), st.get("activated"), st.get("fullscreen"),
                st.get("id")))
        if key == state["last_log"]:
            return
        state["last_log"] = key
        _log("kiosk.wayfire", {"caption": caption, "stage": tag,
                               "state": st})

    def _reapply_fullscreen():
        try:
            geom = getattr(win, "_jellyfish_geometry", None)
            if geom:
                win.geometry(geom)
            win.attributes("-topmost", True)
            win.attributes("-fullscreen", True)
            win.update_idletasks()
            win.lift()
            win.focus_force()
        except Exception:
            pass

    def _remap():
        if not _alive() or state["remaps"] >= 2:
            return
        state["remaps"] += 1
        _log("kiosk.wayfire_remap", {"caption": caption,
                                     "try": state["remaps"]})
        try:
            win.withdraw()
            win.update_idletasks()
            win.deiconify()
            win.update_idletasks()
        except Exception:
            return
        _reapply_fullscreen()
        try:
            win.after(150, _reapply_fullscreen)
        except Exception:
            pass
        # Po przemapowaniu sprawdzamy szybciej, czy widok już jest mapped.
        for delay in (250, 700, 1500, 3000):
            try:
                win.after(delay, lambda: _check("post-remap", True))
            except Exception:
                pass

    def _check(tag, allow_remap=False):
        if not _alive():
            return
        st = wayfire_view_state(caption)
        if st is None:
            # Kompozytor jeszcze nie widzi okna (mapowanie w toku).
            _log_state(tag, None)
            if allow_remap and state["remaps"] < 2:
                try:
                    win.lift()
                    win.focus_force()
                except Exception:
                    pass
            return

        if not st["mapped"]:
            # Widok istnieje, ale nie jest skomponowany (niewidoczna
            # blokada). Najpierw delikatna próba, potem przemapowanie.
            _log_state(tag, st)
            try:
                win.lift()
                win.focus_force()
            except Exception:
                pass
            if allow_remap:
                _remap()
            return

        if not st["activated"]:
            _log_state(tag, st)
            try:
                win.lift()
                win.attributes("-topmost", True)
                win.focus_force()
            except Exception:
                pass
            if state["focus_requests"] < 4:
                state["focus_requests"] += 1
                wayfire_focus_id(st["id"])
            elif allow_remap:
                _remap()
            return

        # mapped + activated: pilnujemy jeszcze pełnego ekranu (po remapie
        # Wayfire potrafi zgubić _NET_WM_STATE_FULLSCREEN).
        if not st["fullscreen"]:
            _reapply_fullscreen()
            try:
                win.attributes("-fullscreen", True)
            except Exception:
                pass
            if allow_remap and state["remaps"] < 2:
                _remap()
            return

        _log_state(tag, st)

    # Harmonogram: wczesne sprawdzenia tylko obserwują (mapowanie może
    # trwać chwilę); od ~1,2 s wolno już naprawiać fokus/remapem.
    for delay, allow in ((0, False), (500, False), (1200, True),
                         (2200, True), (3500, True), (5500, True)):
        try:
            win.after(delay, lambda allow=allow: _check(
                "early" if not allow else "late", allow))
        except Exception:
            pass


def enforce_async(win, caption):
    """Po pokazaniu okna dopina resztę: kilkukrotnie uruchamia skrypt KWin
    (okno może jeszcze nie istnieć w chwili pierwszego wywołania), aktywuje
    je i - jeśli `splash` nie dostał fokusu - wraca do zwykłego typu okna.

    Na Wayfire (bez KWin) zamiast skryptu KWin sprawdzamy realny stan widoku
    w kompozytorze - patrz `_enforce_wayfire`.
    """
    if is_wayfire_session() and not is_kde_session():
        try:
            _enforce_wayfire(win, caption)
        except Exception as e:
            _log("kiosk.wayfire_error", e)
        return

    def _apply():
        try:
            ok = apply_lock_flags()
        except Exception:
            ok = False
        _log("kiosk.apply", {"caption": caption, "ok": ok})

    def _check_focus():
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        try:
            focused = bool(win.focus_displayof())
        except Exception:
            focused = False
        if focused:
            return
        # `splash` bywa nieaktywowalny w niektórych konfiguracjach KWin.
        # Wtedy wracamy do zwykłego okna, ale NATYCHMIAST ponawiamy skrypt
        # KWin: zmiana typu okna kasuje ustawione wcześniej `noBorder` /
        # `skipTaskbar` i okno blokady dostawało ramkę oraz wpis w pasku
        # zadań - dokładnie to wyglądało jak „to nadal zwykłe okno”.
        try:
            if str(win.attributes("-type")) == "splash":
                win.attributes("-type", "normal")
        except Exception:
            pass
        try:
            win.lift()
            win.attributes("-topmost", True)
            win.attributes("-fullscreen", True)
            win.focus_force()
        except Exception:
            pass
        ok = False
        try:
            ok = bool(activate(caption))
        except Exception:
            ok = False
        _log("kiosk.apply", {"caption": caption, "ok": ok,
                             "after": "type-normal"})
        if not ok:
            # Skrypt KWin nie zadziałał, więc typ `normal` oznaczałby okno
            # z ramką i wpisem w pasku zadań. Wracamy do `splash` - lepiej
            # blokada bez ramki (wejście i tak trzyma grab) niż zwykłe okno.
            try:
                win.attributes("-type", "splash")
            except Exception:
                pass

    # Skrypt KWin musi zadziałać także po tym, jak okno zmieni typ i po
    # każdym ponownym mapowaniu. Kilka prób rozłożonych w czasie (zamiast
    # dwóch) pokrywa wolne kompozytory i animacje startowe KDE.
    for delay in (0, 300, 900, 1800, 3200, 6000):
        try:
            threading.Timer(delay / 1000.0, _apply).start()
        except Exception:
            pass
    for delay in (1200, 2200, 3000, 4500):
        try:
            win.after(delay, _check_focus)
        except Exception:
            pass

