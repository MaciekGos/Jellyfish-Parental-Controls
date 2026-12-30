import tkinter as tk
import sys
import threading
import queue
import time

_q = queue.Queue()
_root = None
_thread = None
_lock = threading.Lock()

# KDE (i część innych paneli X11) bierze nazwę aplikacji w taskbarze z
# WM_CLASS. Dla zwykłego Toplevel Tk ustawia instancję na "!toplevel", a nie
# na nazwę aplikacji - dlatego zamiast "Jellyfish" widać było "python3".
# Każde okno dostaje własny, niewidoczny Frame-rodzica i nazwę "jellyfish";
# dzięki temu ścieżka widgetu kończy się na "jellyfish" i WM_CLASS to
# "jellyfish", "Jellyfish" dla KAŻDEGO okna, także gdy kilka jest otwartych.
def create_toplevel(master=None, name="jellyfish", **kwargs):
    """Tworzy Toplevel z poprawnym WM_CLASS dla paska zadań."""
    parent = master if master is not None else get_root()
    holder = tk.Frame(parent)
    holder._jellyfish_holder = True
    kwargs.setdefault("class_", "Jellyfish")
    win = tk.Toplevel(holder, name=name, **kwargs)
    win._jellyfish_holder = holder

    def _cleanup_holder(event=None):
        if event is not None and event.widget is not win:
            return
        try:
            holder.destroy()
        except tk.TclError:
            pass

    win.bind("<Destroy>", _cleanup_holder, add="+")
    return win


def fit_window_to_screen(win, width, height, margin_x=48, margin_y=96,
                         min_width=300, min_height=220):
    """Ustawia rozmiar okna tak, żeby zmieścił się na ekranie, i centruje je.

    Tk na małych ekranach (np. 1024x600) inaczej rysuje okno poza pulpitem.
    Zwraca faktycznie użyte (szerokość, wysokość).
    """
    try:
        sw = max(1, int(win.winfo_screenwidth()))
        sh = max(1, int(win.winfo_screenheight()))
    except tk.TclError:
        sw, sh = 1280, 800
    width = max(1, int(width))
    height = max(1, int(height))
    max_w = max(1, sw - max(0, int(margin_x)))
    max_h = max(1, sh - max(0, int(margin_y)))
    w = min(width, max_w)
    h = min(height, max_h)
    # Na ekranie mniejszym niż minimum i tak nie da się zmieścić minimum -
    # wtedy okno zajmuje cały dostępny ekran zamiast wystawać poza niego.
    if sw >= min_width:
        w = max(min_width, w)
    else:
        w = sw
    if sh >= min_height:
        h = max(min_height, h)
    else:
        h = sh
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2)
    win.geometry(f"{w}x{h}+{x}+{y}")
    return w, h


def _worker():
    global _root
    # Ukryty root ma poprawną nazwę/klasę aplikacji. Widoczne okna tworzymy
    # przez create_toplevel(), bo sam Toplevel nie dziedziczy instancji
    # WM_CLASS w sposób, którego oczekuje panel zadań.
    _root = tk.Tk(baseName="Jellyfish", className="Jellyfish")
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


def call(fn, timeout=2.0):
    """Wywołuje `fn` w wątku Tk i czeka na wynik (albo `None` przy timeout)."""
    # Wywołanie z samego wątku Tk nie może czekać na siebie (deadlock).
    if _thread is not None and threading.current_thread() is _thread:
        return fn()
    done = threading.Event()
    box = {}

    def _runner():
        try:
            box["value"] = fn()
        except Exception as e:
            box["error"] = e
        finally:
            done.set()

    schedule(_runner)
    if not done.wait(timeout):
        return None
    if "error" in box:
        raise box["error"]
    return box.get("value")


def release_stale_grab():
    """Zwalnia grab Tk trzymany przez niewidoczne okno.

    Po awarii overlayu (pauza/blokada) zostawał `grab_set_global` na oknie,
    którego użytkownik już nie widzi. X11 przekazywał wtedy WSZYSTKIE
    kliknięcia i klawisze do tego okna - panel admina i pole PIN-u były
    widoczne, ale zupełnie nieklikalne. Zwracamy True, jeśli coś zwolniono.
    """
    def _do():
        try:
            current = _root.grab_current()
        except Exception:
            return False
        if current is None:
            return False
        try:
            holder = current.winfo_toplevel()
            visible = bool(holder.winfo_viewable()) and holder.state() != "withdrawn"
        except Exception:
            visible = False
        if visible:
            return False
        try:
            current.grab_release()
        except Exception:
            pass
        try:
            holder.destroy()
        except Exception:
            pass
        return True

    try:
        return bool(call(_do, timeout=1.5))
    except Exception:
        return False


def keep_on_top(win, interval_ms=400):
    """Pilnuje, zeby okno-popup bylo zawsze na wierzchu (bez kradziezy fokusa).

    Co `interval_ms` ponownie ustawia -topmost i na Windows podnosi okno;
    konczy sie samo po zniszczeniu okna. Moze byc wolane z dowolnego watku.
    Na Linuxie nie wolamy lift() w petli, bo kompozytor moglby mrugac
    (okna override-redirect i tak sa nad zwyklymi oknami).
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
