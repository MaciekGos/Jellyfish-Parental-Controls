
import psutil
import ctypes
import sys
import time
import subprocess

VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002

GAME_NAMES = {
    "eurotrucks2.exe": "Euro Truck Simulator 2",
    "ets2_x64.exe": "Euro Truck Simulator 2",
    "americantruck.exe": "American Truck Simulator",
    "ats.exe": "American Truck Simulator",
    "cs2.exe": "Counter-Strike 2",
    "csgo.exe": "Counter-Strike: GO",
    "minecraft.exe": "Minecraft",
    "javaw.exe": "Minecraft (Java)",
    "fortnite.exe": "Fortnite",
    "robloxplayerbeta.exe": "Roblox",
    "gtav.exe": "GTA V",
    "gta5.exe": "GTA V",
}

class GameDetector:
    def __init__(self, config):
        self.config = config

    def get_running_game(self) -> str | None:

        game_processes = self.config.get_game_processes()
        try:
            for proc in psutil.process_iter(["name"]):
                name = proc.info["name"].lower() if proc.info["name"] else ""
                if name in game_processes:
                    return GAME_NAMES.get(name, name)
        except Exception:
            pass
        return None

    def get_running_game_process(self) -> str | None:

        game_processes = self.config.get_game_processes()
        try:
            for proc in psutil.process_iter(["name"]):
                name = proc.info["name"].lower() if proc.info["name"] else ""
                if name in game_processes:
                    return name
        except Exception:
            pass
        return None

    def send_escape(self, game_name: str = None):
        if sys.platform != "win32":
            return
        try:

            game_proc = self.get_running_game_process()
            if game_proc:
                self._focus_game_window(game_proc)
                time.sleep(0.3)

            self._send_key(VK_ESCAPE)
            time.sleep(0.1)
            self._send_key(VK_ESCAPE)

        except Exception as e:
            print(f"[GameDetector] Błąd wysyłania Escape: {e}")

    def _focus_game_window(self, process_name: str):

        try:
            user32 = ctypes.windll.user32

            found_hwnd = [None]

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int))
            def enum_callback(hwnd, lparam):

                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                try:
                    import psutil
                    proc = psutil.Process(pid.value)
                    if proc.name().lower() == process_name.lower():
                        if user32.IsWindowVisible(hwnd):
                            found_hwnd[0] = hwnd
                            return False
                except Exception:
                    pass
                return True

            user32.EnumWindows(enum_callback, 0)

            if found_hwnd[0]:
                user32.SetForegroundWindow(found_hwnd[0])
                user32.BringWindowToTop(found_hwnd[0])

        except Exception as e:
            print(f"[GameDetector] Błąd focusu okna: {e}")

    @staticmethod
    def _send_key(vk_code: int):

        INPUT_KEYBOARD = 1
        KEYEVENTF_KEYUP = 0x0002

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class INPUT(ctypes.Structure):
            class _INPUT(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT)]
            _anonymous_ = ("_input",)
            _fields_ = [("type", ctypes.c_ulong), ("_input", _INPUT)]

        extra = ctypes.c_ulong(0)
        ii = INPUT()
        ii.type = INPUT_KEYBOARD
        ii.ki.wVk = vk_code
        ii.ki.wScan = 0
        ii.ki.dwFlags = 0
        ii.ki.time = 0
        ii.ki.dwExtraInfo = ctypes.pointer(extra)

        ctypes.windll.user32.SendInput(1, ctypes.byref(ii), ctypes.sizeof(ii))
        time.sleep(0.05)

        ii.ki.dwFlags = KEYEVENTF_KEYUP
        ctypes.windll.user32.SendInput(1, ctypes.byref(ii), ctypes.sizeof(ii))
