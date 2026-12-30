
import tkinter as tk
import sys
import threading
import queue
import time

_q = queue.Queue()
_root = None
_thread = None
_lock = threading.Lock()

def _worker():
    global _root
    _root = tk.Tk()
    _root.withdraw()

    def _log_callback_exception(exc, val, tb):
        import debug_log
        debug_log.log("tk_callback_exception", val)

    _root.report_callback_exception = _log_callback_exception

    def _tick():
        try:
            while True:
                fn = _q.get_nowait()
                try:
                    fn()
                except Exception as e:
                    import debug_log
                    debug_log.log("tk_manager_scheduled_fn", e)
        except queue.Empty:
            pass
        _root.after(20, _tick)

    _root.after(20, _tick)
    _root.mainloop()

def _ensure():
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_worker, daemon=True, name="TkMain")
        _thread.start()
    for _ in range(300):
        if _root is not None:
            return
        time.sleep(0.01)

def schedule(fn):

    _ensure()
    _q.put(fn)

def keep_on_top(win, interval_ms=400):
    """Pilnuje, zeby okno-popup bylo zawsze na wierzchu (bez kradziezy fokusa).

    Co `interval_ms` ponownie ustawia -topmost i na Windows podnosi okno;
    konczy sie samo po zniszczeniu okna. Moze byc wolane z dowolnego watku.
    """
    def _apply():
        lift = sys.platform == "win32"

        def _tick():
            try:
                if not win.winfo_exists():
                    return
                win.attributes("-topmost", True)
                if lift:
                    win.lift()
            except Exception:
                return
            try:
                win.after(interval_ms, _tick)
            except Exception:
                pass

        try:
            win.attributes("-topmost", True)
            if lift:
                win.lift()
            win.after(interval_ms, _tick)
        except Exception:
            pass

    if _thread is not None and threading.current_thread() is _thread:
        _apply()
    else:
        schedule(_apply)


def get_root() -> tk.Tk:
    _ensure()
    return _root
