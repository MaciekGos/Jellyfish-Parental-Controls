#!/bin/sh
# Launcher JellyfishPC wewnątrz Flatpaka.
export PYTHONPATH="/app/share/jellyfishpc:/app/lib/python3.14/site-packages${PYTHONPATH:+:$PYTHONPATH}"
export GI_TYPELIB_PATH="/app/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export LD_LIBRARY_PATH="/app/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TCL_LIBRARY="${TCL_LIBRARY:-/app/lib/tcl8.6}"
export TK_LIBRARY="${TK_LIBRARY:-/app/lib/tk8.6}"
export PYSTRAY_BACKEND=appindicator
export JELLYFISHPC_FLATPAK=1
exec /usr/bin/python3 /app/share/jellyfishpc/main.py "$@"
