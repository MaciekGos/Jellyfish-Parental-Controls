"""python_ipc.py - cienki wrapper dla trybu deweloperskiego.

Cała logika mostka IPC żyje teraz w `ipc_backend.py` w katalogu głównym
projektu. Dzięki temu ten sam kod obsługuje:
  * development:  python ipc_backend.py
  * paczkę:       JellyfishPC.exe --ipc-backend

Ten plik zostaje dla zgodności (starsze skróty/uruchomienia ręczne).
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import ipc_backend  # noqa: E402

if __name__ == "__main__":
    ipc_backend.main()
