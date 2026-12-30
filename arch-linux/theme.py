
_LAST_LOGGED = None


def is_dark_mode() -> bool:
    """Czy zalogowany użytkownik ma w Windows włączony ciemny motyw aplikacji.

    Dwa błędy, przez które tryb ciemny nigdy nie działał:
    1. Klucz nazywa się `AppsUseLightTheme` (0 = ciemny, 1 = jasny).
       Wcześniej czytano nieistniejący `AppsUseDarkTheme`, więc zawsze
       wychodziło „jasny”.
    2. Aplikacja działa z tokenem SYSTEM przesuniętym do sesji (patrz
       watchdog_app.py), a HKEY_CURRENT_USER to wtedy gałąź SYSTEM-u, nie
       zalogowanej osoby. Dlatego czytamy z gałęzi użytkownika w
       HKEY_USERS\\<SID> (SID podaje watchdog w JELLYFISHPC_TARGET_SID).
    """
    import os
    try:
        import winreg
    except Exception:
        return False

    subkey = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

    def _read(root, path):
        key = winreg.OpenKey(root, path)
        try:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            winreg.CloseKey(key)
        return val == 0

    def _log(msg):
        # Theme() powstaje przy każdym oknie - logujemy tylko PIERWSZY wynik
        # w procesie (albo zmianę wyniku), żeby nie zaśmiecać app_debug.log.
        global _LAST_LOGGED
        if msg == _LAST_LOGGED:
            return
        _LAST_LOGGED = msg
        try:
            import debug_log
            debug_log.log("theme.is_dark_mode", detail=msg)
        except Exception:
            pass

    sid = os.environ.get("JELLYFISHPC_TARGET_SID")
    if sid and sid != "S-1-5-18":
        try:
            dark = _read(winreg.HKEY_USERS, sid + "\\" + subkey)
            _log(f"HKEY_USERS\\{sid}: dark={dark}")
            return dark
        except Exception as e:
            _log(f"odczyt HKEY_USERS\\{sid} nieudany: {e}")
    try:
        dark = _read(winreg.HKEY_CURRENT_USER, subkey)
        _log(f"HKEY_CURRENT_USER (sid={sid}): dark={dark}")
        return dark
    except Exception as e:
        _log(f"odczyt HKEY_CURRENT_USER nieudany (sid={sid}): {e}")
        return False


class Theme:
    def __init__(self, dark: bool = None):
        if dark is None:
            dark = is_dark_mode()
        self.dark = dark

        if dark:
            self.BG       = "#0f172a"
            self.BG2      = "#1e293b"
            self.CARD     = "#1e293b"
            self.CARD2    = "#0f172a"
            self.BORDER   = "#334155"
            self.TEXT     = "#f1f5f9"
            self.TEXT2    = "#94a3b8"
            self.MUTED    = "#64748b"
            self.INPUT_BG = "#0f172a"
            self.INPUT_FG = "#f1f5f9"
            self.SEP      = "#334155"
            self.SHADOW   = "#000000"
            self.ACCENT_SOFT    = "#1e1b4b"
            self.ACCENT_SOFT_FG = "#a5b4fc"
            self.DISABLED       = "#334155"
        else:
            self.BG       = "#f1f5f9"
            self.BG2      = "#e2e8f0"
            self.CARD     = "#ffffff"
            self.CARD2    = "#f8fafc"
            self.BORDER   = "#e2e8f0"
            self.TEXT     = "#0f172a"
            self.TEXT2    = "#334155"
            self.MUTED    = "#64748b"
            self.INPUT_BG = "#f8fafc"
            self.INPUT_FG = "#0f172a"
            self.SEP      = "#e2e8f0"
            self.SHADOW   = "#cbd5e1"
            self.ACCENT_SOFT    = "#ede9fe"
            self.ACCENT_SOFT_FG = "#6d28d9"
            self.DISABLED       = "#e2e8f0"

        self.ACCENT = "#7c3aed"
        self.GREEN  = "#16a34a"
        self.RED    = "#dc2626"
        self.ORANGE = "#ea580c"
        self.PURPLE = "#7c3aed"
        self.TEAL   = "#0f766e"
