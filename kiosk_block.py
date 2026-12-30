"""
kiosk_block.py
==============
Blokada dostępu do powłoki Windows (Start Menu / pasek zadań / Task View)
na czas wyświetlania ekranu blokady (LockOverlay).

Dlaczego samo `win.bind("<Super_L>", ...)` w Tkinterze NIE wystarcza:
Klawisz Windows jest przechwytywany przez Explorera (powłokę systemową)
na poziomie systemu operacyjnego, ZANIM komunikat w ogóle trafi do naszego
okna. Dodatkowo Start Menu i pasek zadań to okna powłoki, które Windows
potrafi wyświetlić NAD zwykłym oknem "topmost" - nasz LockOverlay może być
`topmost`, a mimo to Start Menu i tak wyskoczy nad nim.

Rozwiązanie stosowane tutaj (to samo, czego używają aplikacje kioskowe):
  1. Globalny hook klawiatury niskiego poziomu (WH_KEYBOARD_LL), który
     "połyka" naciśnięcia Win / Ctrl+Esc / Alt+Tab / Alt+Esc zanim
     dotrą do powłoki - dzięki temu Start Menu / przełącznik zadań w ogóle
     się nie otwierają.
  2. Fizyczne ukrycie okna paska zadań (Shell_TrayWnd / Shell_SecondaryTrayWnd)
     na czas blokady, na wypadek gdyby użytkownik i tak sięgnął po pasek
     zadań (np. najechaniem myszką przy auto-ukrywaniu).

Hook wymaga wątku z pętlą komunikatów Windows (GetMessage), więc działa
w dedykowanym wątku, który żyje przez cały czas działania aplikacji;
blokowanie klawiszy włącza/wyłącza się flagą `enable()/disable()`, więc
nie trzeba za każdym razem zakładać/zdejmować hooka.
"""

import ctypes
from ctypes import wintypes
import threading
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# --- stałe WinAPI ---------------------------------------------------------
WH_KEYBOARD_LL = 13

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_L = 0x4C
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_F4 = 0x73
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12  # Alt

SW_HIDE = 0
SW_SHOW = 5

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

LOWLEVELKEYBOARDPROC = ctypes.WINFUNCTYPE(
    LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
]

# --- stan modułu -----------------------------------------------------------
_enabled = threading.Event()          # czy hook ma AKTYWNIE blokować klawisze
_thread = None
_thread_id_lock = threading.Lock()
_thread_id = None
_hook_handle = None
_ready = threading.Event()            # hook wątku zainstalowany i gotowy

# Windows+L: systemowy skrót jest obsługiwany przez Windows (nie da się go
# "przejąć" i zamienić na własne okno), ale hook widzi go PRZED powłoką.
# Dzięki temu możemy w tym samym momencie pokazać ekran blokady Jellyfish -
# po odblokowaniu Windows użytkownik zastanie ekran z PIN-em, a nie pulpit.
_win_l_callback = None
_win_l_lock = threading.Lock()
_last_win_l = 0.0

# Pauza i ekran blokady mogą być otwarte jednocześnie (np. rodzic blokuje
# komputer w chwili, gdy dziecko ma włączoną pauzę). Licznik trzyma blokadę
# do momentu zamknięcia OSTATNIEGO overlayu - inaczej zamknięcie pauzy
# zdejmowałoby kiosk spod aktywnego ekranu blokady.
_lock_count = 0
_lock_count_lock = threading.Lock()


def _is_down(vk):
    return (user32.GetAsyncKeyState(vk) & 0x8000) != 0


def _fire_win_l():
    global _last_win_l
    now = time.time()
    with _win_l_lock:
        if now - _last_win_l < 1.5:
            return
        _last_win_l = now
    callback = _win_l_callback
    if callback is None:
        return

    def _run():
        try:
            callback()
        except Exception as e:
            print(f"[kiosk_block] Win+L callback error: {e}")

    threading.Thread(target=_run, daemon=True, name="WinLLock").start()


def set_win_l_callback(callback):
    """Rejestruje akcję wykonywaną przy Windows+L (także poza blokadą).
    None wyłącza obserwację. Sam skrót NADAL działa systemowo."""
    global _win_l_callback
    _win_l_callback = callback
    if callback is not None:
        ensure_hook_thread()


def _low_level_handler(nCode, wParam, lParam):
    if nCode == 0:
        info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        vk = info.vkCode
        # Wykrywamy Windows+L, gdy NIE trwa blokada (podczas blokady klawisz
        # Windows jest celowo połykany i skrót nie może zadziałać).
        if (wParam in (WM_KEYDOWN, WM_SYSKEYDOWN) and vk == VK_L
                and not _enabled.is_set()
                and (_is_down(VK_LWIN) or _is_down(VK_RWIN))):
            _fire_win_l()

    if nCode == 0 and _enabled.is_set():
        info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        vk = info.vkCode

        if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
            # Klawisz Windows (lewy/prawy) -> nie otwieraj Start Menu
            if vk in (VK_LWIN, VK_RWIN):
                return 1
            # Ctrl+Esc -> to alternatywny skrót otwierający Start Menu
            if vk == VK_ESCAPE and _is_down(VK_CONTROL):
                return 1
            # Alt+Tab / Alt+Esc -> przełącznik zadań / kolejkowanie okien
            if vk in (VK_TAB, VK_ESCAPE) and _is_down(VK_MENU):
                return 1
            # Alt+F4 / Alt+Space -> zamknięcie okna lub menu systemowe
            if vk in (VK_F4, VK_SPACE) and _is_down(VK_MENU):
                return 1
            # Ctrl+Shift+Esc -> Menedżer zadań (dziecko nie może zabić
            # aplikacji ani watchdoga podczas blokady/pauzy)
            if vk == VK_ESCAPE and _is_down(VK_CONTROL) and _is_down(VK_SHIFT):
                return 1

    return user32.CallNextHookEx(None, nCode, wParam, lParam)


_callback = LOWLEVELKEYBOARDPROC(_low_level_handler)


def _thread_main():
    global _hook_handle, _thread_id
    with _thread_id_lock:
        _thread_id = kernel32.GetCurrentThreadId()

    # "Pusta" pompa komunikatów musi istnieć zanim zainstalujemy hook,
    # żeby wątek na pewno miał kolejkę komunikatów.
    msg = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    hmod = kernel32.GetModuleHandleW(None)
    _hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, _callback, hmod, 0)
    _ready.set()
    if not _hook_handle:
        print("[kiosk_block] Nie udało się zainstalować hooka klawiatury "
              f"(błąd {ctypes.GetLastError()})")
        return

    try:
        while True:
            bRet = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if bRet == 0 or bRet == -1:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        if _hook_handle:
            user32.UnhookWindowsHookEx(_hook_handle)
            _hook_handle = None


def ensure_hook_thread():
    """Uruchamia (jeśli jeszcze nie działa) wątek z hookiem klawiatury.
    Bezpieczne do wywołania wielokrotnie / z wielu miejsc."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _ready.clear()
    _thread = threading.Thread(target=_thread_main, daemon=True,
                                name="KioskKeyboardHook")
    _thread.start()
    _ready.wait(timeout=2.0)


def enable():
    """Zaczyna faktycznie połykać Win / Ctrl+Esc / Alt+Tab / Alt+Esc."""
    ensure_hook_thread()
    _enabled.set()


def disable():
    """Przestaje blokować klawisze (hook zostaje zainstalowany, ale
    przepuszcza wszystko dalej - tańsze niż zdejmowanie/zakładanie hooka)."""
    _enabled.clear()


def shutdown():
    """Całkowicie zamyka wątek hooka (np. przy zamykaniu aplikacji)."""
    global _lock_count
    with _lock_count_lock:
        _lock_count = 0
    disable()
    try:
        show_taskbar()
    except Exception:
        pass
    tid = None
    with _thread_id_lock:
        tid = _thread_id
    if tid:
        user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)


# --- pasek zadań ------------------------------------------------------------

def _iter_taskbar_hwnds():
    hwnds = []
    h = user32.FindWindowW("Shell_TrayWnd", None)
    if h:
        hwnds.append(h)
    h2 = user32.FindWindowExW(None, None, "Shell_SecondaryTrayWnd", None)
    while h2:
        hwnds.append(h2)
        h2 = user32.FindWindowExW(None, h2, "Shell_SecondaryTrayWnd", None)
    return hwnds


def hide_taskbar():
    """Ukrywa pasek zadań na WSZYSTKICH monitorach (nie da się w niego
    kliknąć ani go zobaczyć)."""
    try:
        for h in _iter_taskbar_hwnds():
            user32.ShowWindow(h, SW_HIDE)
    except Exception as e:
        print(f"[kiosk_block] hide_taskbar error: {e}")


def show_taskbar():
    """Przywraca pasek zadań (wywołać przy odblokowaniu)."""
    try:
        for h in _iter_taskbar_hwnds():
            user32.ShowWindow(h, SW_SHOW)
    except Exception as e:
        print(f"[kiosk_block] show_taskbar error: {e}")


def lock():
    """Wygodne wywołanie zbiorcze: włącz blokadę klawiszy + ukryj pasek.

    Wywołania są zliczane - dopóki choć jeden overlay (pauza albo ekran
    blokady) jest otwarty, powłoka pozostaje zablokowana."""
    global _lock_count
    with _lock_count_lock:
        _lock_count += 1
    enable()
    hide_taskbar()


def unlock():
    """Zwalnia JEDNO zajęcie blokady; powłokę przywraca dopiero ostatnie."""
    global _lock_count
    with _lock_count_lock:
        if _lock_count <= 0:
            # Nie zdejmuj blokady, której nikt nie założył - to chroni
            # przed wyścigiem „pauza zamyka się po blokadzie rodzica”.
            return
        _lock_count -= 1
        remaining = _lock_count
    if remaining == 0:
        disable()
        show_taskbar()
