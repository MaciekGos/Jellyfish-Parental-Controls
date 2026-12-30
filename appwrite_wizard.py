"""
appwrite_wizard.py - kreator połączenia z Appwrite.

WSPÓLNE dla onboardingu (krok „Połączenie z Appwrite”, osadzony w oknie
kreatora - patrz AppwriteWizard) i Panelu Rodzica (Urządzenia -> „Zmień
połączenie z Appwrite” - własne okno, patrz open_window()).

Jest tu JEDEN przycisk: „Połącz z Appwrite”. Otwiera przeglądarkę, loguje do
Appwrite (OAuth2 + PKCE na localhost, patrz appwrite_local_oauth.py) i SAM
tworzy/wybiera projekt „Jellyfish Parental Controls Database” wraz z wymaganą
bazą, tabelami i kontem do logowania API - bez żadnego serwera pośredniego.
Zostaje też opcja ręcznego wpisania danych istniejącego projektu (adres API,
Project ID, e-mail i hasło użytkownika; baza i tabele muszą już istnieć -
patrz appwrite_schema.py).

Kreator NIC nie zapisuje sam - na końcu oddaje wynik (on_finish) do
commit_config().
"""

import threading
import time
import tkinter as tk
import window_dialog as messagebox

# NOWE: zgody wymagane PRZED każdym połączeniem z bazą danych - zarówno
# automatycznym (OAuth + PKCE na localhost), jak i ręcznym wklejeniem
# danych istniejącego projektu. Patrz _add_consent_checkboxes() niżej.
TERMS_URL = "https://jellyfish-controls.netlify.app/terms"
PRIVACY_URL = "https://jellyfish-controls.netlify.app/privacy"
DB_CHANGES_URL = "https://jellyfish-controls.netlify.app/databasegenerating"


class _ModernCheck(tk.Canvas):
    """Nowoczesny checkbox rysowany na Canvas (zaokrąglony kwadrat w kolorze
    akcentu + biały ptaszek) zamiast systemowego tk.Checkbutton, który wygląda
    jak z Windowsa 2007. Zachowuje się jak checkbox: klik przełącza stan,
    `get()` zwraca zaznaczenie, `command` jest wołane po każdej zmianie.
    Po `set_locked(True)` nie reaguje na klik (zostaje w obecnym stanie)."""

    def __init__(self, parent, th, command=None, size=20):
        super().__init__(parent, width=size, height=size, bg=parent["bg"],
                         highlightthickness=0, bd=0, cursor="hand2")
        self._th = th
        self._size = size
        self._command = command
        self._checked = False
        self._locked = False
        self._hover = False
        self.bind("<Button-1>", lambda e: self.invoke())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._draw()

    # --- stan -----------------------------------------------------------
    def get(self) -> bool:
        return self._checked

    def invoke(self) -> None:
        if self._locked:
            return
        self._checked = not self._checked
        self._draw()
        if self._command:
            self._command()

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self.config(cursor="arrow" if locked else "hand2")
        self._draw()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover and not self._locked
        self._draw()

    # --- rysowanie ------------------------------------------------------
    def _rounded(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.create_polygon(pts, smooth=True, **kw)

    def _draw(self) -> None:
        th = self._th
        self.delete("all")
        pad = 2
        s = self._size
        if self._checked:
            fill = th.MUTED if self._locked else th.ACCENT
            self._rounded(pad, pad, s - pad, s - pad, 6, fill=fill, outline=fill)
            self.create_line(s * 0.28, s * 0.52, s * 0.44, s * 0.68, s * 0.74, s * 0.34,
                             fill="white", width=2, capstyle="round", joinstyle="round")
        else:
            edge = th.ACCENT if self._hover else th.BORDER
            self._rounded(pad, pad, s - pad, s - pad, 6, fill=th.CARD,
                          outline=edge, width=2)


class _Consent:
    """Stan trzech checkboxów zgody. Wywołanie obiektu (`consent()`) zwraca
    True, gdy WSZYSTKIE są zaznaczone. `set_locked(True)` blokuje checkboxy
    w obecnym stanie (nie da się ich już odznaczyć) - używane od chwili
    kliknięcia „Połącz z Appwrite” aż do zakończenia / błędu połączenia."""

    def __init__(self):
        self._checks = []
        self.remember = None            # opcjonalny checkbox „automatyczne odnawianie”

    def __call__(self) -> bool:
        return all(c.get() for c in self._checks)

    def remember_value(self) -> bool:
        """Czy użytkownik zaznaczył zapamiętanie (zaszyfrowanych) danych logowania."""
        return bool(self.remember is not None and self.remember.get())

    def set_locked(self, locked: bool) -> None:
        for c in self._checks + ([self.remember] if self.remember is not None else []):
            try:
                c.set_locked(locked)
            except Exception:
                pass


def _add_consent_checkboxes(host, th, pad, width, on_change):
    """Buduje trzy zgody (regulamin / polityka prywatności / zmiany
    wprowadzane na koncie Appwrite użytkownika) - wymagane PRZED połączeniem
    z bazą danych, zarówno przyciskiem „Połącz z Appwrite” (OAuth), jak i
    ręcznym zapisaniem danych istniejącego projektu. Każda zgoda to osobna
    „karta” z nowoczesnym checkboxem (_ModernCheck). Kliknięcie w podkreślony
    tekst otwiera odpowiednią stronę w domyślnej przeglądarce użytkownika
    (patrz browser_open.py); kliknięcie w resztę karty lub w sam checkbox
    przełącza zgodę. `on_change` jest wołane przy KAŻDEJ zmianie - wołający
    używa tego, żeby włączyć/wyłączyć przycisk łączący z bazą. Zwraca obiekt
    `_Consent` (wywołanie = czy wszystkie zaznaczone; `.set_locked(bool)` =
    blokada po kliknięciu „Połącz”)."""
    consent = _Consent()
    frame = tk.Frame(host, bg=th.BG)
    frame.pack(anchor="w", padx=pad, pady=(2, 10), fill="x")

    def add_row(label_key, url):
        row = tk.Frame(frame, bg=th.CARD, highlightthickness=1,
                       highlightbackground=th.BORDER, highlightcolor=th.BORDER)
        row.pack(fill="x", pady=3)
        inner = tk.Frame(row, bg=th.CARD)
        inner.pack(fill="x", padx=10, pady=8)

        cb = _ModernCheck(inner, th, command=on_change)
        cb.pack(side="left", padx=(0, 10))

        link = tk.Label(inner, text=lang.t(label_key), bg=th.CARD, fg=th.ACCENT,
                        font=("Segoe UI", 9, "underline"), cursor="hand2",
                        wraplength=max(180, width - pad * 2 - 80), justify="left",
                        anchor="w")
        link.pack(side="left", fill="x", expand=True)
        link.bind("<Button-1>", lambda e, u=url: browser_open.open_url(u))

        # Klik w puste miejsce karty też przełącza zgodę (większy cel kliku).
        for w in (row, inner):
            w.bind("<Button-1>", lambda e, c=cb: c.invoke())
        consent._checks.append(cb)

    add_row("sbw_consent_terms", TERMS_URL)
    add_row("sbw_consent_privacy", PRIVACY_URL)
    add_row("sbw_consent_dbchanges", DB_CHANGES_URL)

    # Opcjonalne (NIE wymagane do połączenia, domyślnie odznaczone): zapamiętanie
    # zaszyfrowanych danych logowania do bezobsługowego odnawiania sesji.
    row = tk.Frame(frame, bg=th.CARD, highlightthickness=1,
                   highlightbackground=th.BORDER, highlightcolor=th.BORDER)
    row.pack(fill="x", pady=(10, 3))
    inner = tk.Frame(row, bg=th.CARD)
    inner.pack(fill="x", padx=10, pady=8)
    cb = _ModernCheck(inner, th)
    cb.pack(side="left", padx=(0, 10))
    txt = tk.Label(inner, text=lang.t("sbw_remember_opt"), bg=th.CARD, fg=th.TEXT,
                   font=("Segoe UI", 9), wraplength=max(180, width - pad * 2 - 80),
                   justify="left", anchor="w")
    txt.pack(side="left", fill="x", expand=True)
    for w in (row, inner, txt):
        w.bind("<Button-1>", lambda e, c=cb: c.invoke())
    consent.remember = cb

    return consent


import lang
import icons
import paths
import browser_open
import broker_client
import appwrite_client
import appwrite_schema
import debug_log


# ---------------------------------------------------------------------------
# Zapis wyniku
# ---------------------------------------------------------------------------

def commit_config(result: dict):
    """Zapisuje wynik kreatora: adres API, Project ID/bazy i SESJĘ - przez
    brokera, który szyfruje ją DPAPI (patrz appwrite_client.commit_connection).
    E-mail i hasło użytkownika projektu broker zapamiętuje (zaszyfrowane) TYLKO,
    gdy użytkownik zaznaczył automatyczne odnawianie - aplikacja ich nie widzi. Rzuca
    wyjątek, gdy broker jest niedostępny - nie ma zapasowego zapisu jawnym
    tekstem."""
    appwrite_client.commit_connection(result)


def start_oauth_connect(on_update, on_done, on_error, keep_password=False):
    """Uruchamia lokalny przepływ OAuth2 + PKCE (appwrite_local_oauth.py):
    logowanie w domyślnej przeglądarce użytkownika, utworzenie/wybór projektu,
    schemat bazy i konto API. Wszystko w wątku w tle.

    on_update(status) - „awaiting_callback” / „awaiting_project” /
    „provisioning” / „finishing”; on_done(result_dict) po sukcesie;
    on_error(msg) przy błędzie. Zwraca słownik stop_flag ({"stop": bool}) albo
    None, gdy nie udało się wystartować. Nic w tle nie uruchamia tego samo -
    wymaga świadomego kliknięcia „Połącz”/„Zmień połączenie” przez usera."""
    import appwrite_local_oauth
    cur = appwrite_client._load_config()
    hint = {"project_id": cur.get("project_id", ""), "user_id": cur.get("account_user_id", "")}
    return appwrite_local_oauth.start(on_update, on_done, on_error, hint, keep_password)


def _oauth_status_key(status):
    return {
        "awaiting_project": "sbw_status_choose_org",
        "awaiting_existing_project": "sbw_status_choose_project",
        "awaiting_organization": "sbw_status_create_org",
        "provisioning": "sbw_status_provisioning",
    }.get(status, "sbw_status_working")


# ---------------------------------------------------------------------------
# Ekran ładowania - animowany spinner w istniejącym tk.Label (bez ttk, żeby
# nie odstawać stylistycznie od reszty ręcznie stylowanej apki).
# ---------------------------------------------------------------------------

_SPIN_TICK_MS = 70


class _Spinner:
    def __init__(self, widget, root, fg_muted):
        self._widget = widget
        self._root = root
        self._fg_muted = fg_muted
        self._default_fg = fg_muted
        self._running = False
        self._i = 0
        self._text = ""
        self._frames = icons.spinner_frames(16, fg_muted)

    def start(self, text, fg=None):
        self._text = text
        color = fg or self._default_fg
        if color != self._fg_muted:
            self._fg_muted = color
            self._frames = icons.spinner_frames(16, color)
        if not self._running:
            self._running = True
            self._i = 0
            self._tick()

    def update_text(self, text):
        """Zmienia komunikat bez przerywania animacji (kolejny _tick() sam
        go podstawi)."""
        self._text = text

    def stop(self, final_text=None, fg=None, icon=None):
        self._running = False
        if final_text is not None:
            color = fg or self._fg_muted
            icons.set_text(self._widget, icon, final_text, 16, color, "bold")

    def _tick(self):
        if not self._running:
            return
        if self._frames:
            self._widget.config(image=self._frames[self._i % len(self._frames)],
                                text=" " + self._text, compound="left",
                                fg=self._fg_muted)
            self._widget.image = self._frames[self._i % len(self._frames)]
        else:
            self._widget.config(text=self._text, fg=self._fg_muted)
        self._i += 1
        self._root.after(_SPIN_TICK_MS, self._tick)


class _ProgressBar:
    def __init__(self, parent, root, th):
        self._root = root
        self._running = False
        self._position = 0.0
        self._direction = 1
        self._canvas = tk.Canvas(parent, height=16, bg=parent["bg"],
                                 highlightthickness=0, bd=0)
        self._canvas.bind("<Configure>", lambda _e: self._draw())
        self._track = self._canvas.create_line(
            4, 8, 100, 8, fill=th.SEP, width=8, capstyle="round")
        self._segment = self._canvas.create_line(
            4, 8, 38, 8, fill=th.ACCENT, width=8, capstyle="round")

    def start(self):
        if not self._canvas.winfo_manager():
            self._canvas.pack(fill="x", pady=(2, 10))
        if not self._running:
            self._running = True
            self._position = 0.0
            self._direction = 1
            self._tick()

    def stop(self):
        self._running = False
        self._canvas.pack_forget()

    def _draw(self):
        width = max(40, self._canvas.winfo_width())
        y = 8
        segment_width = min(96, width / 3)
        self._canvas.coords(self._track, 4, y, width - 4, y)
        self._canvas.coords(
            self._segment, self._position, y,
            min(width - 4, self._position + segment_width), y)

    def _tick(self):
        if not self._running:
            return
        width = max(40, self._canvas.winfo_width())
        segment_width = min(96, width / 3)
        limit = max(0, width - 4 - segment_width)
        self._position += self._direction * 5
        if self._position >= limit:
            self._position = limit
            self._direction = -1
        elif self._position <= 0:
            self._position = 0
            self._direction = 1
        self._draw()
        self._root.after(20, self._tick)


# ---------------------------------------------------------------------------
# Widoki Tkinter
# ---------------------------------------------------------------------------

class AppwriteWizard:
    """Ekran osadzony w oknie onboardingu (patrz onboarding.py step2)."""

    def __init__(self, parent_win, host, th, width, pad, on_finish, on_skip, min_height=420):
        self.parent_win = parent_win
        self.host = host
        self.th = th
        self.width = width
        self.pad = pad
        self.on_finish = on_finish
        self.on_skip = on_skip
        self.min_height = min_height
        self._stop_flag = None
        self._base_height = min_height
        self._cancelled = False
        self._operation_id = 0

    def cancel(self):
        """Stop an active OAuth flow and ignore any callbacks after exit."""
        self._cancelled = True
        self._operation_id += 1
        if self._stop_flag is not None:
            self._stop_flag["stop"] = True
        if hasattr(self, "progress_bar"):
            self.progress_bar.stop()
        if hasattr(self, "spinner"):
            self.spinner.stop()
        if getattr(self, "_busy", False):
            self._set_busy(False)

    def _cancel_active(self):
        if not self._busy:
            return
        self._cancelled = True
        self._operation_id += 1
        if self._stop_flag is not None:
            self._stop_flag["stop"] = True
        self._show_final_status(lang.t("sbw_err_cancelled"),
                                fg=self.th.MUTED, icon="warning")
        self._set_busy(False)

    def _post(self, callback):
        try:
            self.parent_win.after(0, callback)
        except tk.TclError:
            pass

    def start(self):
        th, pad = self.th, self.pad
        for w in self.host.winfo_children():
            w.destroy()

        # --- Nagłówek: ikonka bazy + tytuł + opis -------------------------
        hero = tk.Frame(self.host, bg=th.BG)
        hero.pack(fill="x", padx=pad, pady=(pad, 12))
        badge = tk.Frame(hero, bg=th.ACCENT_SOFT, padx=10, pady=10)
        badge.pack(side="left", anchor="n")
        icons.label(badge, "database", 22, th.ACCENT_SOFT_FG,
                    bg=th.ACCENT_SOFT).pack()
        hero_text = tk.Frame(hero, bg=th.BG)
        hero_text.pack(side="left", fill="x", expand=True, padx=(12, 0))
        tk.Label(hero_text, text=lang.t("sbw_title"), bg=th.BG, fg=th.TEXT,
                 font=("Segoe UI", 15, "bold"), anchor="w").pack(fill="x")
        tk.Label(hero_text, text=lang.t("sbw_sub"), bg=th.BG, fg=th.MUTED,
                 font=("Segoe UI", 9),
                 wraplength=max(180, self.width - 2 * pad - 80),
                 justify="left", anchor="w").pack(fill="x", pady=(2, 0))

        # Obecne połączenie - karta z zieloną ikoną i samym adresem hosta
        # (pełny URL bywa długi i łamie układ).
        try:
            cur_url = ""
            if appwrite_client.is_configured():
                cur_url = (appwrite_client._load_config() or {}).get(
                    "project_url", "")
        except Exception:
            cur_url = ""
        if cur_url:
            conn = tk.Frame(self.host, bg=th.CARD, highlightthickness=1,
                            highlightbackground=th.BORDER)
            conn.pack(fill="x", padx=pad, pady=(0, 10))
            conn_in = tk.Frame(conn, bg=th.CARD)
            conn_in.pack(fill="x", padx=14, pady=12)
            icons.label(conn_in, "check-circle", 18, th.GREEN,
                        bg=th.CARD).pack(side="left")
            conn_text = tk.Frame(conn_in, bg=th.CARD)
            conn_text.pack(side="left", fill="x", expand=True, padx=(10, 0))
            tk.Label(conn_text, text=lang.t("sbw_current_conn"), bg=th.CARD,
                     fg=th.TEXT, font=("Segoe UI", 9, "bold"),
                     anchor="w").pack(fill="x")
            try:
                from urllib.parse import urlparse
                conn_host = urlparse(cur_url).netloc or cur_url
            except Exception:
                conn_host = cur_url
            tk.Label(conn_text, text=conn_host, bg=th.CARD, fg=th.MUTED,
                     font=("Segoe UI", 8), anchor="w", justify="left",
                     wraplength=max(160, self.width - 2 * pad - 80)).pack(
                         fill="x", pady=(2, 0))

        status_area = tk.Frame(self.host, bg=th.CARD, highlightthickness=1,
                               highlightbackground=th.BORDER, highlightcolor=th.BORDER)
        status_area.pack(anchor="w", padx=pad, fill="x", pady=(0, 10))
        self.status_lbl = tk.Label(status_area, text="", bg=th.CARD, fg=th.MUTED,
                                    font=("Segoe UI", 9),
                                    wraplength=max(180, self.width - 2 * pad - 56),
                                    justify="left")
        self.status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        self.spinner = _Spinner(self.status_lbl, self.parent_win, th.MUTED)
        self.progress_bar = _ProgressBar(status_area, self.parent_win, th)

        # NOWE: zgody wymagane PRZED połączeniem z bazą - patrz
        # _add_consent_checkboxes() na górze pliku. Przycisk "Połącz"
        # nie działa, dopóki wszystkie trzy nie są zaznaczone.
        self._busy = False
        tk.Label(self.host, text=lang.t("sbw_section_perms"), bg=th.BG,
                 fg=th.MUTED, font=("Segoe UI", 8, "bold"), anchor="w").pack(
                     anchor="w", padx=pad, pady=(2, 2))
        self._consent_ok = _add_consent_checkboxes(
            self.host, th, pad, self.width, self._refresh_gating)

        actions = tk.Frame(self.host, bg=th.BG)
        actions.pack(anchor="w", padx=pad, pady=(8, 0))
        self.connect_btn = tk.Label(actions, text=lang.t("sbw_connect_btn"), bg=th.ACCENT,
                                     fg="white", font=("Segoe UI", 10, "bold"),
                                     cursor="hand2", padx=20, pady=10)
        self.connect_btn.pack(side="left")
        self.cancel_btn = tk.Label(actions, text=lang.t("sbw_cancel_btn"),
                                   bg=th.CARD, fg=th.RED,
                                   font=("Segoe UI", 9, "bold"),
                                   cursor="hand2", padx=12, pady=9)
        self.cancel_btn.bind("<Button-1>", lambda _e: self._cancel_active())

        self.manual_lbl = tk.Label(self.host, text=lang.t("sbw_manual_toggle"), bg=th.BG,
                                    fg=th.ACCENT, font=("Segoe UI", 9, "underline"),
                                    cursor="hand2")
        self.manual_lbl.pack(anchor="w", padx=pad, pady=(16, 4))
        self.manual_frame = tk.Frame(self.host, bg=th.BG)
        self.manual_lbl.bind("<Button-1>", lambda e: self._toggle_manual())

        skip_lbl = tk.Label(self.host, text=lang.t("sbw_skip_btn"), bg=th.BG,
                             fg=th.MUTED, font=("Segoe UI", 9, "underline"), cursor="hand2")
        skip_lbl.pack(anchor="w", padx=pad, pady=(18, 0))
        skip_lbl.bind("<Button-1>", lambda e: self.on_skip())

        self._manual_shown = False
        self._entries = {}
        self._manual_save_btn = None
        self._refresh_gating()  # przycisk startuje WYŁĄCZONY - zgody puste

        # Zapamiętujemy wysokość okna TAKĄ, JAKĄ onboarding.py już ustawił
        # (win.geometry(...) przed wejściem w step2) - do tego wracamy przy
        # zwinięciu formularza ręcznego. Zapamiętujemy też bazową wysokość
        # samego `host` (bez pól ręcznych) - patrz _resize_to_fit().
        try:
            self.parent_win.update_idletasks()
            self._base_height = max(self.parent_win.winfo_height(), self.min_height)
            self._host_base_reqheight = self.host.winfo_reqheight()
        except Exception:
            self._host_base_reqheight = 0

    def _resize_to_fit(self):
        """Naprawia ucinanie treści po rozwinięciu formularza ręcznego:
        okno onboardingu ma stały rozmiar (win.resizable(False, False) w
        onboarding.py) i NIE rośnie samo, gdy _toggle_manual() dopakowuje
        4 dodatkowe pola + przycisk - .geometry() da się jednak wywołać
        programowo mimo resizable(False, False).

        Liczymy PRZYROST wysokości `host` względem stanu bazowego
        (self._host_base_reqheight, zapamiętanego w start() zanim
        formularz ręczny został pokazany choć raz) i o tyle powiększamy
        okno - bez zgadywania, ile miejsca zajmuje nagłówek onboardingu
        nad `host`. Przy zwinięciu formularza host wraca do bazowej
        wysokości, więc delta=0 i okno samo wraca do rozmiaru sprzed
        rozwinięcia."""
        try:
            self.parent_win.update_idletasks()
            current_req = self.host.winfo_reqheight()
            delta = max(0, current_req - self._host_base_reqheight)
            target = self._base_height + delta + (16 if delta > 0 else 0)
            screen_h = self.parent_win.winfo_screenheight() - 80
            target = min(target, screen_h)
            self.parent_win.geometry(f"{self.width}x{int(target)}")
        except Exception:
            pass

    def _toggle_manual(self):
        th, pad = self.th, self.pad
        self._manual_shown = not self._manual_shown
        for w in self.manual_frame.winfo_children():
            w.destroy()
        if not self._manual_shown:
            self.manual_frame.pack_forget()
            self._resize_to_fit()
            return
        self.manual_frame.pack(anchor="w", padx=pad, fill="x", pady=(4, 0))
        fields = [
            ("project_url", lang.t("sbw_field_url")),
            ("project_id", lang.t("sbw_field_project_id")),
            ("account_email", lang.t("sbw_field_email")),
            ("account_password", lang.t("sbw_field_password")),
        ]
        for key, label in fields:
            tk.Label(self.manual_frame, text=label, bg=th.BG, fg=th.MUTED,
                     font=("Segoe UI", 8, "bold"), anchor="w").pack(
                         fill="x", pady=(8, 2))
            field_wrap = tk.Frame(self.manual_frame, bg=th.INPUT_BG,
                                  highlightthickness=1,
                                  highlightbackground=th.BORDER,
                                  highlightcolor=th.ACCENT)
            field_wrap.pack(fill="x")
            e = tk.Entry(field_wrap, bg=th.INPUT_BG, fg=th.INPUT_FG,
                         insertbackground=th.INPUT_FG, relief="flat", bd=0,
                         highlightthickness=0, font=("Segoe UI", 9))
            e.pack(fill="x", ipady=6, padx=6)
            self._entries[key] = e

        save_btn = tk.Label(self.manual_frame, text=lang.t("sbw_manual_save_btn"),
                             bg=th.ACCENT, fg="white", font=("Segoe UI", 9, "bold"),
                             cursor="hand2", padx=12, pady=6)
        save_btn.pack(anchor="w", pady=(10, 0))
        save_btn.bind("<Button-1>", lambda e: self._save_manual())
        self._manual_save_btn = save_btn
        self._resize_to_fit()
        self._refresh_gating()  # nowy przycisk też startuje wg stanu zgód

    def _set_widget_enabled(self, widget, enabled, active_bg, active_fg, click_handler):
        """Etykiety pełnią tu rolę przycisków (patrz reszta apki) - Tk nie
        ma dla nich wbudowanego .config(state=...), więc „wyłączenie”
        oznacza: przygaszony kolor + zdjęcie obsługi kliknięcia."""
        th = self.th
        if enabled:
            widget.config(bg=active_bg, fg=active_fg, cursor="hand2")
            widget.bind("<Button-1>", click_handler)
        else:
            widget.config(bg=th.CARD, fg=th.MUTED, cursor="arrow")
            widget.unbind("<Button-1>")

    def _set_busy(self, busy: bool):
        """Blokuje „Połącz z Appwrite” i przełącznik ręcznego wpisu na czas
        trwania połączenia - bez tego dało się kliknąć drugi raz w trakcie
        trwania połączenia i uruchomić dwie równoległe sesje OAuth."""
        self._busy = busy
        th = self.th
        # Od kliknięcia „Połącz z Appwrite” (albo „Zapisz” w formularzu
        # ręcznym) zgód nie da się już odznaczyć; po błędzie wracają do
        # normalnego stanu, żeby dało się spróbować ponownie.
        self._consent_ok.set_locked(busy)
        if busy:
            self.cancel_btn.pack(side="left", padx=(10, 0))
            self.manual_lbl.config(fg=th.MUTED, cursor="arrow")
            self.manual_lbl.unbind("<Button-1>")
        else:
            self.cancel_btn.pack_forget()
            self.manual_lbl.config(fg=th.ACCENT, cursor="hand2")
            self.manual_lbl.bind("<Button-1>", lambda e: self._toggle_manual())
        self._refresh_gating()

    def _refresh_gating(self):
        """NAPRAWA: „Połącz z Appwrite” (i „Zapisz” w formularzu ręcznym)
        muszą działać dopiero po zaznaczeniu WSZYSTKICH trzech zgód
        (regulamin, polityka prywatności, zmiany na koncie Appwrite) - a
        do tego dalej nie mogą się dać kliknąć w trakcie trwającego już
        połączenia (patrz _set_busy). Ta metoda liczy oba warunki naraz i
        jest wołana zarówno przy zmianie checkboxa, jak i przy zmianie
        busy - więc stan przycisku zawsze odzwierciedla oba na raz."""
        th = self.th
        enabled = self._consent_ok() and not self._busy
        self._set_widget_enabled(self.connect_btn, enabled, th.ACCENT, "white",
                                  lambda e: self._connect())
        if self._manual_save_btn is not None:
            self._set_widget_enabled(self._manual_save_btn, enabled, th.ACCENT, "white",
                                      lambda e: self._save_manual())

    def _save_manual(self):
        url = self._entries["project_url"].get().strip().rstrip("/")
        project_id = self._entries["project_id"].get().strip()
        email = self._entries["account_email"].get().strip()
        password = self._entries["account_password"].get().strip()
        if not url or not project_id or not email or not password:
            messagebox.showerror(lang.t("ok"), lang.t("sbw_manual_incomplete"),
                                  parent=self.parent_win)
            return

        # Logowanie wykonuje BROKER (hasło trafia od razu do jego zaszyfrowanego
        # magazynu i służy mu do automatycznego odnawiania sesji), do zapisania (adres i Project ID same w sobie nic nie odblokują - tabele
        # mają uprawnienia tylko dla zalogowanych, patrz appwrite_schema.py).
        self._cancelled = False
        self._operation_id += 1
        operation_id = self._operation_id
        self._set_busy(True)
        self._show_working_status(lang.t("sbw_status_working"))

        keep = self._consent_ok.remember_value()

        def work():
            try:
                result = appwrite_client.provision_manual(url, project_id, email, password, keep)
            except Exception as e:
                debug_log.log("appwrite_wizard._save_manual", detail=str(e)[:300])
                self._post(lambda: self._fail(
                    lang.t("sbw_manual_login_failed"), operation_id))
                return

            def finish():
                if self._cancelled or operation_id != self._operation_id:
                    return
                self._show_final_status(
                    lang.t("sbw_status_done"), fg=self.th.TEXT, icon="check-circle")
                self.on_finish(result)
            self._post(finish)

        threading.Thread(target=work, daemon=True).start()

    def _connect(self):
        self._cancelled = False
        self._operation_id += 1
        operation_id = self._operation_id
        self._set_busy(True)
        self._show_working_status(lang.t("sbw_status_opening"))
        self._stop_flag = start_oauth_connect(
            on_update=lambda s: self._post(
                lambda: self._on_update(s, operation_id)),
            on_done=lambda r: self._post(
                lambda: self._on_done(r, operation_id)),
            on_error=lambda m: self._post(
                lambda: self._fail(m, operation_id)),
            keep_password=self._consent_ok.remember_value(),
        )

    def _on_update(self, status, operation_id):
        if self._cancelled or operation_id != self._operation_id:
            return
        if status == "finishing":
            self.spinner.stop()
            self.status_lbl.pack_forget()
            self.progress_bar.start()
            return
        if status == "awaiting_organization":
            self._show_working_status(
                lang.t("sbw_status_create_org"), fg=self.th.TEXT)
            return
        if status == "awaiting_organization":
            self._show_working_status(lang.t(_oauth_status_key(status)), fg=self.th.TEXT)
            return
        self._show_working_status(lang.t(_oauth_status_key(status)))

    def _on_done(self, result, operation_id):
        if self._cancelled or operation_id != self._operation_id:
            return
        result = dict(result)
        result["connected_via"] = "oauth"
        self._show_final_status(
            lang.t("sbw_status_done"), fg=self.th.TEXT, icon="check-circle")
        self.on_finish(result)

    def _fail(self, msg, operation_id=None):
        """Wspólne dla błędu OAuth i błędu logowania ręcznego - zatrzymuje
        spinner, pokazuje komunikat i ODBLOKOWUJE przyciski, żeby dało się
        spróbować ponownie bez zamykania/otwierania okna od nowa."""
        if (self._cancelled or
                (operation_id is not None and operation_id != self._operation_id)):
            return
        self._show_final_status(msg, fg=self.th.RED, icon="warning")
        self._set_busy(False)

    def _show_working_status(self, text, fg=None):
        self.progress_bar.stop()
        if not self.status_lbl.winfo_manager():
            self.status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        self.spinner.start(text, fg=fg)

    def _show_final_status(self, text, fg, icon):
        self.progress_bar.stop()
        if not self.status_lbl.winfo_manager():
            self.status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        self.spinner.stop(text, fg=fg, icon=icon)


class _WizardWindow:
    """Uproszczony wrapper .win/.set_busy()/.set_message() - zgodny z tym,
    czego oczekuje wywołujący kod w tray_app.py (on_finish(res, wiz))."""

    def __init__(self, win, status_lbl, spinner, th, on_release=None,
                 progress_bar=None):
        self.win = win
        self._status_lbl = status_lbl
        self._spinner = spinner
        self._th = th
        self._on_release = on_release
        self._progress_bar = progress_bar

    def set_busy(self, text):
        self._spinner.start(text)

    def set_message(self, text):
        if self._progress_bar is not None:
            self._progress_bar.stop()
        if not self._status_lbl.winfo_manager():
            self._status_lbl.pack(
                anchor="w", fill="x", expand=True, padx=12, pady=9)
        self._spinner.stop(text if text else None, fg=self._th.MUTED)
        if not text:
            self._status_lbl.config(text="", image="")
            self._status_lbl.image = None
            # Pusty komunikat = anulowanie (patrz tray_app.open_change_appwrite):
            # przycisk i zgody wracają do normalnego stanu.
            if self._on_release is not None:
                self._on_release()


def open_window(parent, th, on_finish, finish_label=None):
    """Osadza kreator Appwrite w Panelu Rodzica zamiast otwierać osobne okno."""
    win = tk.Frame(parent, bg=th.BG)
    win.place(relx=0, rely=0, relwidth=1, relheight=1)
    win.lift()

    pad = 20
    tk.Label(win, text=lang.t("sbw_title"), bg=th.BG, fg=th.TEXT,
             font=("Segoe UI", 14, "bold")).pack(pady=(pad, 4), padx=pad, anchor="w")
    tk.Label(win, text=lang.t("sbw_sub"), bg=th.BG, fg=th.MUTED, font=("Segoe UI", 9),
             wraplength=460 - 2 * pad, justify="left").pack(
                 padx=pad, anchor="w", fill="x", pady=(0, 14))

    status_area = tk.Frame(win, bg=th.CARD, highlightthickness=1,
                           highlightbackground=th.BORDER, highlightcolor=th.BORDER)
    status_area.pack(padx=pad, fill="x", pady=(0, 10))
    status_lbl = tk.Label(
        status_area, text="", bg=th.CARD, fg=th.MUTED,
        font=("Segoe UI", 9), wraplength=max(180, 460 - 2 * pad - 56),
        justify="left")
    status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
    spinner = _Spinner(status_lbl, win, th.MUTED)
    progress_bar = _ProgressBar(status_area, win, th)

    # NOWE: te same zgody co w AppwriteWizard.start() - patrz
    # _add_consent_checkboxes() na górze pliku.
    consent_ok = _add_consent_checkboxes(win, th, pad, 460, lambda: _refresh_gating())

    actions = tk.Frame(win, bg=th.BG)
    actions.pack(padx=pad, anchor="w", pady=(0, 12))
    connect_btn = tk.Label(
        actions, text=lang.t(finish_label or "sbw_connect_btn"), bg=th.ACCENT,
        fg="white", font=("Segoe UI", 10, "bold"),
        cursor="hand2", padx=16, pady=9)
    connect_btn.pack(side="left")
    cancel_btn = tk.Label(
        actions, text=lang.t("sbw_cancel_btn"), bg=th.CARD, fg=th.RED,
        font=("Segoe UI", 9, "bold"), cursor="hand2", padx=12, pady=9)
    cancel_btn.bind("<Button-1>", lambda _e: _cancel_active())
    close_btn = tk.Label(
        actions, text=lang.t("close"), bg=th.CARD, fg=th.MUTED,
        font=("Segoe UI", 9, "bold"), cursor="hand2", padx=12, pady=9)
    close_btn.pack(side="left", padx=(10, 0))

    _busy = {"v": False}
    _closed = {"v": False}
    _operation_id = {"v": 0}
    _oauth_active = {"v": False}
    _stop_flag = {"v": None}

    def _refresh_gating():
        if consent_ok() and not _busy["v"]:
            connect_btn.config(bg=th.ACCENT, fg="white", cursor="hand2")
            connect_btn.bind("<Button-1>", lambda e: _connect())
        else:
            connect_btn.config(bg=th.CARD, fg=th.MUTED, cursor="arrow")
            connect_btn.unbind("<Button-1>")

    def _set_busy(busy):
        _busy["v"] = busy
        # Po kliknięciu „Połącz” zgód nie da się już odznaczyć (wracają do
        # normalnego stanu dopiero po błędzie / anulowaniu).
        consent_ok.set_locked(busy)
        if busy:
            cancel_btn.pack(side="left", padx=(10, 0))
        else:
            cancel_btn.pack_forget()
        _refresh_gating()

    def _post(operation_id, callback):
        try:
            win.after(0, lambda: callback() if
                     not _closed["v"] and operation_id == _operation_id["v"] else None)
        except tk.TclError:
            pass

    def _cancel_active():
        if not _busy["v"] or _closed["v"]:
            return
        _operation_id["v"] += 1
        if _stop_flag["v"] is not None:
            _stop_flag["v"]["stop"] = True
        _oauth_active["v"] = False
        progress_bar.stop()
        spinner.stop(lang.t("sbw_err_cancelled"), fg=th.MUTED, icon="warning")
        _set_busy(False)

    def _close():
        if _busy["v"] and not _oauth_active["v"]:
            return
        _closed["v"] = True
        if _stop_flag["v"] is not None:
            _stop_flag["v"]["stop"] = True
        _oauth_active["v"] = False
        spinner.stop()
        progress_bar.stop()
        win.destroy()

    close_btn.bind("<Button-1>", lambda _e: _close())

    wiz = _WizardWindow(win, status_lbl, spinner, th,
                        on_release=lambda: _set_busy(False),
                        progress_bar=progress_bar)

    _refresh_gating()  # przycisk startuje WYŁĄCZONY - zgody puste

    def _done(result, operation_id):
        if _closed["v"] or operation_id != _operation_id["v"]:
            return
        result = dict(result)
        result["connected_via"] = "oauth"
        progress_bar.stop()
        if not status_lbl.winfo_manager():
            status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        spinner.stop(lang.t("sbw_status_done"), fg=th.TEXT, icon="check-circle")
        cancel_btn.pack_forget()
        _oauth_active["v"] = False
        _stop_flag["v"] = None
        # Zostaje wyłączony - dalszy ciąg (ewentualna migracja danych,
        # patrz tray_app.py) prowadzi `wiz.set_busy(...)` sam dalej;
        # klik w to samo miejsce drugi raz nie powinien już nic zrobić.
        on_finish(result, wiz)

    def _err(msg, operation_id):
        if _closed["v"] or operation_id != _operation_id["v"]:
            return
        progress_bar.stop()
        if not status_lbl.winfo_manager():
            status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        spinner.stop(msg, fg=th.RED, icon="warning")
        _oauth_active["v"] = False
        _stop_flag["v"] = None
        _set_busy(False)

    def _update(status, operation_id):
        if _closed["v"] or operation_id != _operation_id["v"]:
            return
        if status == "finishing":
            spinner.stop()
            status_lbl.pack_forget()
            progress_bar.start()
            return
        progress_bar.stop()
        if not status_lbl.winfo_manager():
            status_lbl.pack(anchor="w", fill="x", expand=True, padx=12, pady=9)
        fg = th.TEXT if status == "awaiting_organization" else None
        spinner.start(lang.t(_oauth_status_key(status)), fg=fg)

    def _connect():
        if _busy["v"] or _closed["v"]:
            return
        _operation_id["v"] += 1
        operation_id = _operation_id["v"]
        _oauth_active["v"] = True
        _set_busy(True)
        spinner.start(lang.t("sbw_status_opening"))
        _stop_flag["v"] = start_oauth_connect(
            on_update=lambda s: _post(operation_id, lambda: _update(s, operation_id)),
            on_done=lambda r: _post(operation_id, lambda: _done(r, operation_id)),
            on_error=lambda m: _post(operation_id, lambda: _err(m, operation_id)),
            keep_password=consent_ok.remember_value(),
        )

    return win
