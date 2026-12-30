import tkinter as tk

import lang
from theme import Theme


def _show(parent, title, message, kind, choices):
    try:
        host = parent.winfo_toplevel()
        if not host.winfo_exists():
            return False
    except tk.TclError:
        return False

    th = Theme()
    overlay = tk.Frame(host, bg=th.BG)
    overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
    overlay.lift()

    accent = th.RED if kind == "error" else th.ACCENT
    card = tk.Frame(
        overlay, bg=th.CARD, padx=26, pady=24,
        highlightthickness=1, highlightbackground=th.BORDER,
    )
    card.place(relx=0.5, rely=0.5, anchor="center", width=460)

    tk.Label(
        card, text=title, bg=th.CARD, fg=accent,
        font=("Segoe UI", 10, "bold"), anchor="w",
    ).pack(fill="x")
    tk.Label(
        card, text=message, bg=th.CARD, fg=th.TEXT,
        font=("Segoe UI", 10), anchor="w", justify="left",
        wraplength=396,
    ).pack(fill="x", pady=(10, 22))

    result = {"value": False}
    escape_binding = None

    def close(value=False):
        result["value"] = value
        if escape_binding is not None:
            try:
                host.unbind("<Escape>", escape_binding)
            except tk.TclError:
                pass
        try:
            overlay.grab_release()
        except tk.TclError:
            pass
        try:
            overlay.destroy()
        except tk.TclError:
            pass

    def cancel_event(_event):
        close(False)
        return "break"

    escape_binding = host.bind("<Escape>", cancel_event, add="+")

    buttons = tk.Frame(card, bg=th.CARD)
    buttons.pack(fill="x")
    for label, value, primary in choices:
        button = tk.Button(
            buttons, text=label, command=lambda v=value: close(v),
            bg=th.ACCENT if primary else th.INPUT_BG,
            fg="white" if primary else th.TEXT,
            activebackground=th.ACCENT, activeforeground="white",
            font=("Segoe UI", 9, "bold"), relief="flat", bd=0,
            padx=18, pady=8, cursor="hand2",
        )
        button.pack(side="right", padx=(8, 0))

    try:
        overlay.grab_set()
        buttons.winfo_children()[-1].focus_set()
        overlay.wait_window(overlay)
    except tk.TclError:
        pass
    return result["value"]


def showinfo(title, message, parent=None, **_kwargs):
    if parent is None:
        return False
    _show(parent, title, message, "info", [(lang.t("ok"), True, True)])
    return True


def showerror(title, message, parent=None, **_kwargs):
    if parent is None:
        return False
    _show(parent, title, message, "error", [(lang.t("ok"), True, True)])
    return True


def askyesno(title, message, parent=None, **_kwargs):
    if parent is None:
        return False
    return bool(_show(
        parent, title, message, "question",
        [
            (lang.t("no"), False, False),
            (lang.t("yes"), True, True),
        ],
    ))
