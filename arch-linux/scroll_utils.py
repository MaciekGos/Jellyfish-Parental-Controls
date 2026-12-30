"""scroll_utils.py - spójna, płynna obsługa scrolla kółkiem myszy dla
przewijalnych list w Panelu Rodzica i kreatorze konfiguracji (onboarding).

Co tu rozwiązujemy:

1. Scroll działał tylko nad samym canvasem, a nie nad kartami/przyciskami
   leżącymi na nim (w Tkinterze <MouseWheel> trafia tylko do widgetu pod
   kursorem). Rozwiązanie: jedno globalne `bind_all` na okno.

2. Scroll był skokowy. Rozwiązanie: `yscrollincrement=1` (1 jednostka = 1
   piksel) i przesunięcie liczone w pikselach z siły obrotu kółka.

3. NAPRAWA (zakładka „Dzieci” nie reagowała na kółko): Panel Rodzica ma
   KILKA przewijanych sekcji w jednym oknie, a każde wywołanie
   `bind_all("<MouseWheel>")` NADPISYWAŁO poprzednie - działała więc tylko
   ostatnio utworzona sekcja (i to nawet wtedy, gdy była ukryta). Teraz
   wszystkie canvasy danego okna trafiają do rejestru, a JEDEN handler
   przewija ten, który jest aktualnie WIDOCZNY (i pod kursorem).

4. NAPRAWA (w sekcji Appwrite dało się „wyjechać” w pustą strefę nad górą
   treści): Tk pozwala przesunąć widok poza scrollregion, gdy treść jest
   krótsza niż okno. Teraz przewijamy tylko, gdy treść faktycznie jest
   wyższa niż widoczny obszar, i nigdy poza jej górną/dolną krawędź.
"""

import tkinter as tk

_REGISTRY_ATTR = "_jfpc_scroll_canvases"


def _content_overflows(canvas: tk.Canvas) -> bool:
    """True, gdy zawartość jest wyższa niż widoczny obszar canvasu."""
    try:
        top, bottom = canvas.yview()
        return (bottom - top) < 0.9999
    except tk.TclError:
        return False


def fit_scrollregion(canvas: tk.Canvas, content: tk.Misc, window_id) -> None:
    """Utrzymuje `scrollregion` canvasu tak, żeby NIGDY nie był niższy niż
    sam canvas. Dzięki temu, gdy treść jest krótsza niż okno (np. sekcja
    Appwrite), nie da się przesunąć widoku w „pustą strefę” nad górą - region
    ma wtedy dokładnie wysokość okna i nie ma dokąd przewijać. Gdy treść jest
    wyższa, region = wysokość treści. Wołać raz po utworzeniu `window_id`
    (create_window) - podpina się pod zmiany rozmiaru obu elementów."""
    def _update(_event=None):
        try:
            w = max(canvas.winfo_width(), 1)
            h = max(content.winfo_reqheight(), canvas.winfo_height(), 1)
            canvas.itemconfig(window_id, width=w)
            canvas.configure(scrollregion=(0, 0, w, h))
            top, bottom = canvas.yview()
            if (bottom - top) >= 0.9999 and top != 0.0:
                canvas.yview_moveto(0.0)
        except tk.TclError:
            pass
    content.bind("<Configure>", _update, add="+")
    canvas.bind("<Configure>", _update, add="+")
    _update()


def _pointer_inside(canvas: tk.Canvas, x_root: int, y_root: int) -> bool:
    try:
        x0, y0 = canvas.winfo_rootx(), canvas.winfo_rooty()
        return (x0 <= x_root < x0 + canvas.winfo_width()
                and y0 <= y_root < y0 + canvas.winfo_height())
    except tk.TclError:
        return False


def bind_smooth_scroll(canvas: tk.Canvas, toplevel: tk.Misc, px_per_notch: int = 70):
    """Rejestruje `canvas` do płynnego scrolla kółkiem w oknie `toplevel`.

    Można wołać wiele razy dla różnych canvasów tego samego okna - każdy
    trafia do rejestru, a kółko przewija ten widoczny, nad którym jest
    kursor. Scroll nad innym oknem (np. popupem) nie rusza okna pod spodem.
    """
    canvas.configure(yscrollincrement=1)

    registry = getattr(toplevel, _REGISTRY_ATTR, None)
    if registry is not None:
        registry.append((canvas, px_per_notch))
        return

    registry = [(canvas, px_per_notch)]
    setattr(toplevel, _REGISTRY_ATTR, registry)

    def _pick(event):
        mapped = []
        for c, px in registry:
            try:
                if c.winfo_exists() and c.winfo_ismapped():
                    mapped.append((c, px))
            except tk.TclError:
                continue
        if not mapped:
            return None
        for c, px in mapped:
            if _pointer_inside(c, event.x_root, event.y_root):
                return c, px
        return mapped[0]

    def _on_scroll(event):
        # Windows potrafi dostarczyć <MouseWheel> do okna Z FOKUSEM, a nie do
        # widgetu pod kursorem - dlatego NIE polegamy na event.widget, tylko
        # na pozycji kursora na ekranie: scrollujemy, gdy kursor jest nad
        # tym oknem (a nie np. nad popupem czy innym programem).
        try:
            under = toplevel.winfo_containing(event.x_root, event.y_root)
            if under is None or under.winfo_toplevel() is not toplevel:
                return
        except (tk.TclError, AttributeError, KeyError):
            return
        picked = _pick(event)
        if picked is None:
            return
        c, px = picked
        if not _content_overflows(c):
            return  # nie ma co przewijać - nie wyjeżdżamy w pustą strefę
        # Windows: delta = wielokrotność 120 na „klik” kółka.
        steps = int(-1 * (event.delta / 120) * px)
        try:
            top, bottom = c.yview()
            if steps < 0 and top <= 0.0:
                return
            if steps > 0 and bottom >= 1.0:
                return
            c.yview_scroll(steps, "units")
            # Domknięcie: po ruchu nie pozwalamy zostać poza krawędziami.
            top, bottom = c.yview()
            if top < 0.0:
                c.yview_moveto(0.0)
            elif bottom > 1.0:
                c.yview_moveto(1.0 - (bottom - top))
        except tk.TclError:
            pass

    def _cleanup(event):
        if event.widget is toplevel:
            try:
                toplevel.unbind_all("<MouseWheel>")
            except tk.TclError:
                pass

    toplevel.bind_all("<MouseWheel>", _on_scroll)
    toplevel.bind("<Destroy>", _cleanup, add="+")
