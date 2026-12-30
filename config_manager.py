
import contextlib
import json
import os
import threading
import time
from datetime import date

import paths
import windows_accounts
import shared_settings
import accounts_store
import broker_client
import debug_log

# Klucze dni tygodnia w kolejności zgodnej z date.weekday() (poniedziałek = 0)
WEEKDAY_KEYS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
]

DEFAULT_CONFIG = {
    "base_daily_limit_minutes": 120,
    "daily_limit_minutes": 120,
    # Osobny limit (w minutach) dla każdego dnia tygodnia. "daily_limit_minutes"
    # jest zawsze przeliczane na podstawie tego słownika przy zmianie dnia
    # (patrz _apply_today_limit_from_weekly) - to on jest źródłem prawdy.
    "weekly_limits": {day: 120 for day in WEEKDAY_KEYS},
    "schedule": {
        "monday":    {"start": "08:00", "end": "22:00"},
        "tuesday":   {"start": "08:00", "end": "22:00"},
        "wednesday": {"start": "08:00", "end": "22:00"},
        "thursday":  {"start": "08:00", "end": "22:00"},
        "friday":    {"start": "08:00", "end": "22:00"},
        "saturday":  {"start": "09:00", "end": "23:00"},
        "sunday":    {"start": "09:00", "end": "22:00"},
    },
    "game_processes": [
        "eurotrucks2.exe", "ets2_x64.exe", "americantruck.exe", "ats.exe",
        "cs2.exe", "csgo.exe", "minecraft.exe", "javaw.exe",
        "fortnite.exe", "roblox.exe", "steam.exe",
    ],
    "warning_sounds": True,
    # Jedyne, bezpośrednio zmieniane źródło prawdy o tym, ile minut zostało
    # dziś do wykorzystania. Dodawanie/odejmowanie czasu (przez rodzica,
    # zdalnie z Appwrite, czy przez sam upływ czasu) ZAWSZE modyfikuje
    # WYŁĄCZNIE tę jedną wartość - bez żadnego osobnego „bonusu”
    # doliczanego do limitu ani osobnego licznika „zużytych” minut, który
    # trzeba by od limitu odejmować (to właśnie ten pośredni mechanizm
    # powodował błędy przy odblokowywaniu ekranu blokady).
    "today_remaining_minutes": 120.0,
    # Czysto informacyjny licznik „ile minut zużyto dziś” - używany TYLKO
    # do wyświetlenia statystyki w Panelu Rodzica/zasobniku. Nie wpływa on
    # w żaden sposób na wyliczanie pozostałego czasu.
    "today_used_minutes": 0.0,
    "today_date": "",
    "today_countdown_available": True,
    # True po uzyciu przycisku "+1 min" na odliczaniu 30->0 - przycisk
    # dziala tylko raz na sesje (dzien); reset przy zmianie dnia.
    "today_one_minute_used": False,
    "active": True,
    # rola/rezerwowa (prawdziwym źródłem prawdy jest accounts_store, patrz
    # get_role/set_role) - trzymana tu też lokalnie na wypadek gdy z jakiegoś
    # powodu nie da się odczytać SID (np. praca poza Windows).
    "role": "child",
    "display_name": "",
}


# Czy w tym procesie zalogowano już przełączenie profilu na brokera
# (żeby nie spamować logu przy każdym utworzeniu ConfigManagera w ipc_backend).
_broker_noted = False


class ConfigManager:
    """Ustawienia i statystyki czasu DLA JEDNEGO konta Windows (SID).
    Każde konto (rodzic albo dziecko) ma swój własny plik w
    paths.PROFILES_DIR, więc kilkoro dzieci na tym samym komputerze ma
    niezależne od siebie limity/statystyki. PIN i język są wspólne dla
    całego komputera - patrz shared_settings.py."""

    def __init__(self):
        self.sid = windows_accounts.get_current_sid()
        self.username = windows_accounts.get_current_username()
        # UWAGA (naprawa błędu "współdzielony czas między użytkownikami"):
        # windows_accounts.get_current_sid() ZAWSZE zwraca teraz jakiś
        # unikalny per-konto identyfikator (prawdziwy SID albo identyfikator
        # zapasowy zapisany w profilu bieżącego użytkownika) - nigdy nie
        # powinniśmy więc trafić do wspólnego, dzielonego przez wszystkich
        # pliku paths.SETTINGS_FILE. Ta gałąź zostaje wyłącznie jako
        # ostateczność (np. testy poza Windows bez żadnego HOME/APPDATA).
        self._file = (
            paths.profile_file_for_sid(self.sid) if self.sid else paths.SETTINGS_FILE
        )
        # True, gdy proces nie ma bezpośredniego dostępu do chronionego pliku
        # profilu (PermissionError) i czyta/zmienia go przez brokera (SYSTEM) -
        # dzięki temu timer, panel i ekran blokady pracują na JEDNYM pliku.
        self._broker_profile = False
        self._data = {}
        self._lock = threading.RLock()
        self._disk_sig = None
        self.load()
        self._reset_if_new_day()

    # ---- profil przez brokera (gdy bezpośredni dostęp = PermissionError) --

    def _broker_apply(self, content):
        self._data = self._merged(content or {})

    def _adopt_broker(self):
        """Przełącza tę instancję na odczyt/zapis profilu przez brokera.
        Zwraca True, gdy broker odpowiedział (profil pochodzi z JEGO pliku)."""
        global _broker_noted
        if not self.sid or self._file == paths.SETTINGS_FILE:
            return False
        try:
            content = broker_client.profile_read(self.sid)
        except Exception as e:
            debug_log.log(
                "config_manager:broker_profile_unavailable",
                detail=f"plik={self._file!r} blad={e} - probuje lokalnego fallbacku",
            )
            return False
        self._broker_profile = True
        self._file = paths.profile_file_for_sid(self.sid)
        self._broker_apply(content)
        self._disk_sig = None
        if not _broker_noted:
            _broker_noted = True
            debug_log.log(
                "config_manager:broker_profile",
                detail=f"brak bezposredniego dostepu do {self._file!r} - profil czytany/zmieniany przez brokera (SYSTEM)",
            )
        return True

    def _broker_mutate(self, action, data=None, strict=False):
        try:
            content = broker_client.profile_mutate(
                action, data or {}, sid=self.sid)
            self._broker_apply(content)
            return True
        except Exception as e:
            debug_log.log("config_manager:broker_profile_mutate_failed",
                          detail="akcja=%s blad=%s" % (action, e))
            if strict:
                raise
            return False

    def _fallback_file(self) -> str:
        """Lokalny plik zapasowy w profilu Windows BIEŻĄCEGO użytkownika -
        zawsze zapisywalny, niezależnie od uprawnień do paths.PROFILES_DIR.
        Używany, gdy program działa bezpośrednio (bez Watchdoga/tokenu
        SYSTEM) w momencie gdy folder danych jest już chroniony - bez tego
        ConfigManager po cichu (albo z nieobsłużonym wyjątkiem) wracał do
        DEFAULT_CONFIG przy KAŻDYM starcie, sprawiając wrażenie, że nic się
        nigdy nie zapisuje."""
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        safe = "".join(c for c in (self.sid or "unknown") if c.isalnum() or c in "-_")
        return os.path.join(base, "JellyfishPC", "_config_fallback", "profiles", f"{safe}.json")

    # ------------------------------------------------------------------
    # Bezpieczny odczyt/zapis profilu - profil czytają i zapisują NARAZ
    # dwa procesy (główna aplikacja z timerem co 1 s oraz panel Electron
    # z ipc_backend.py). Wcześniej każdy z nich trzymał własną kopię w
    # pamięci i zapisywał CAŁY plik: panel odejmował czas, a timer po
    # chwili nadpisywał plik swoją starą wartością („odejmę wszystko i
    # nagle wraca 1 h 57”). Teraz każda zmiana czyta świeży plik pod
    # blokadą międzyprocesową, modyfikuje go i zapisuje atomowo.
    # ------------------------------------------------------------------
    @contextlib.contextmanager
    def _locked(self):
        with self._lock:
            fh = None
            locked = False
            try:
                try:
                    os.makedirs(os.path.dirname(self._file), exist_ok=True)
                    fh = open(self._file + ".lock", "a+b")
                    try:
                        fh.seek(0, os.SEEK_END)
                        if fh.tell() == 0:
                            fh.write(b"0")
                            fh.flush()
                    except Exception:
                        pass
                    deadline = time.time() + 2.0
                    while True:
                        try:
                            fh.seek(0)
                            if os.name == "nt":
                                import msvcrt
                                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                            else:
                                import fcntl
                                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                            locked = True
                            break
                        except Exception:
                            if time.time() >= deadline:
                                break
                            time.sleep(0.01)
                except Exception:
                    pass
                try:
                    yield
                finally:
                    if locked and fh is not None:
                        try:
                            if os.name == "nt":
                                import msvcrt
                                fh.seek(0)
                                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                            else:
                                import fcntl
                                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                        except Exception:
                            pass
            finally:
                try:
                    if fh is not None:
                        fh.close()
                except Exception:
                    pass

    def _disk_signature(self):
        try:
            st = os.stat(self._file)
            return (st.st_mtime_ns, st.st_size)
        except Exception:
            return None

    def _read_loaded(self):
        loaded = {}
        try:
            # Bez wcześniejszego os.path.exists() - ta funkcja połyka
            # PermissionError i zwraca False, przez co proces bez dostępu do
            # chronionego folderu widział "brak pliku" (same domyślne
            # wartości) i nadpisywał nimi profil zapasowy. Otwarcie od razu
            # poprawnie rozróżnia "pliku nie ma" od "nie mam dostępu".
            with open(self._file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, dict):
                loaded = {}
        except FileNotFoundError:
            loaded = {}
        except PermissionError:
            if self._file == paths.SETTINGS_FILE:
                # Rzadka gałąź awaryjna (SID się nie ustalił) - patrz
                # komentarz w __init__.
                try:
                    loaded = broker_client.broker_read("settings")
                except Exception:
                    loaded = {}
            else:
                # Brak dostępu do pliku profilu per-SID - wołający (load /
                # _refresh / _mutate) przełącza się na brokera, a gdy broker
                # nie odpowiada - na lokalny plik zapasowy.
                raise
        except Exception as e:
            debug_log.log("config_manager:load_unexpected_error", exc=e, detail=f"plik={self._file!r}")
            loaded = {}
        return loaded if isinstance(loaded, dict) else {}

    def _merged(self, loaded):
        data = {**DEFAULT_CONFIG, **loaded}

        # Migracja ze starszego modelu (osobny "bonus" doliczany do limitu +
        # osobny licznik "zużytych" minut, z których dopiero wyliczało się
        # pozostały czas) na prostszy i bezpieczniejszy model: jedna,
        # bezpośrednio zmieniana wartość today_remaining_minutes. Robimy to
        # tylko raz, przy pierwszym wczytaniu starego pliku - jeśli plik już
        # ma today_remaining_minutes, nic tu nie ruszamy.
        if "today_remaining_minutes" not in loaded and (
            "today_extra_minutes" in loaded or "today_used_minutes" in loaded
        ):
            old_base = loaded.get("daily_limit_minutes", DEFAULT_CONFIG["daily_limit_minutes"])
            old_extra = loaded.get("today_extra_minutes", 0)
            old_used = loaded.get("today_used_minutes", 0.0)
            data["today_remaining_minutes"] = max(0.0, old_base + old_extra - old_used)
        data.pop("today_extra_minutes", None)
        return data

    def _write_fallback_locked(self, fb):
        try:
            os.makedirs(os.path.dirname(fb), exist_ok=True)
            tmp = fb + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, fb)
            debug_log.log(
                "config_manager:save_permission_denied",
                detail=f"Brak dostepu do {self._file!r} - zapisano zamiast tego do {fb!r}.",
            )
            self._file = fb
        except Exception as e:
            debug_log.log(
                "config_manager:save_fallback_failed", exc=e,
                detail=f"plik={self._file!r} fallback={fb!r} - USTAWIENIA NIE ZOSTALY ZAPISANE NIGDZIE!",
            )

    def _write_locked(self):
        try:
            os.makedirs(os.path.dirname(self._file), exist_ok=True)
        except Exception:
            pass
        tmp = "%s.%s.%s.tmp" % (self._file, os.getpid(), threading.get_ident())
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)
                f.flush()
            for attempt in range(5):
                try:
                    os.replace(tmp, self._file)
                    return
                except PermissionError:
                    raise
                except OSError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02)
        except PermissionError:
            if self._file == paths.SETTINGS_FILE:
                broker_client.broker_write("settings", self._data)
                return
            # Chroniony profil: najpierw przez brokera (wspólny plik dla
            # wszystkich procesów). Dopiero gdy broker nie odpowiada - lokalny
            # plik zapasowy (z danymi właśnie odczytanymi, nie domyślnymi).
            if self._adopt_broker():
                return
            self._write_fallback_locked(self._fallback_file())
        except Exception as e:
            debug_log.log("config_manager:save_failed", exc=e, detail=f"plik={self._file!r}")
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

    def _load_fallback(self):
        """Ostatnia deska ratunku, gdy chronionego profilu nie da się odczytać
        ani bezpośrednio, ani przez brokera: lokalny plik zapasowy w profilu
        użytkownika. Czyta istniejące w nim dane (NIGDY nie zastępuje ich
        domyślnymi wartościami) i pracuje na nim do końca życia procesu."""
        fb = self._fallback_file()
        loaded = {}
        try:
            with open(fb, "r", encoding="utf-8") as f:
                got = json.load(f)
            if isinstance(got, dict):
                loaded = got
        except FileNotFoundError:
            pass
        except Exception as e:
            debug_log.log("config_manager:load_fallback_failed", exc=e,
                          detail=f"plik={self._file!r} fallback={fb!r}")
        self._file = fb
        self._data = self._merged(loaded)
        if self._data != loaded:
            with self._locked():
                self._write_locked()
        self._disk_sig = self._disk_signature()
        debug_log.log(
            "config_manager:load_permission_denied",
            detail=(
                f"Brak dostepu do chronionego profilu - uzywam zapasowego pliku {fb!r} "
                f"(znaleziono wczesniejsze dane: {bool(loaded)}). Prawdopodobna przyczyna: "
                "program uruchomiony bezposrednio (bez Watchdoga/SYSTEM), a broker nie odpowiada."
            ),
        )

    def load(self):
        if self._broker_profile:
            try:
                self._broker_apply(broker_client.profile_read(self.sid))
            except Exception as e:
                debug_log.log("config_manager:broker_profile_read_failed", detail=str(e))
            return
        try:
            with self._locked():
                loaded = self._read_loaded()
                self._data = self._merged(loaded)
                if self._data != loaded:
                    self._write_locked()
                self._disk_sig = self._disk_signature()
            return
        except PermissionError:
            pass
        # Chroniony folder danych i brak bezpośredniego dostępu:
        if self._adopt_broker():
            return
        self._load_fallback()

    def _refresh(self):
        """Wczytuje świeży profil z dysku, jeśli inny proces go zmienił."""
        if self._broker_profile:
            return
        sig = self._disk_signature()
        if sig == self._disk_sig:
            return
        try:
            with self._locked():
                sig = self._disk_signature()
                if sig != self._disk_sig:
                    loaded = self._read_loaded()
                    self._data = self._merged(loaded)
                    self._disk_sig = self._disk_signature()
        except PermissionError:
            if not self._adopt_broker():
                self._load_fallback()

    def save(self):
        if self._broker_profile:
            return
        with self._locked():
            self._write_locked()
            self._disk_sig = self._disk_signature()

    def _mutate(self, fn):
        """Zmiana profilu na świeżych danych z dysku (pod blokadą)."""
        if self._broker_profile:
            return None
        try:
            with self._locked():
                loaded = self._read_loaded()
                data = self._merged(loaded)
                self._data = data
                try:
                    fn(data)
                finally:
                    self._write_locked()
                    self._disk_sig = self._disk_signature()
                return self._data
        except PermissionError:
            # Dostęp do chronionego profilu odebrany w trakcie działania -
            # od teraz wszystkie operacje idą przez brokera.
            self._adopt_broker()
            return None

    def _ensure_day(self, d):
        today = date.today().isoformat()
        if d.get("today_date") == today:
            return False
        d["today_date"] = today
        d["today_used_minutes"] = 0.0
        d["today_countdown_available"] = True
        d["today_one_minute_used"] = False
        weekly = dict(d.get("weekly_limits") or {})
        fallback = d.get("base_daily_limit_minutes", DEFAULT_CONFIG["base_daily_limit_minutes"])
        key = WEEKDAY_KEYS[date.today().weekday()]
        try:
            limit = int(weekly.get(key, fallback))
        except (TypeError, ValueError):
            limit = int(DEFAULT_CONFIG["base_daily_limit_minutes"])
        d["daily_limit_minutes"] = limit
        d["base_daily_limit_minutes"] = limit
        # Nowy dzień -> pełny reset pozostałego czasu do dzisiejszego
        # limitu (bez żadnych przeniesionych z wczoraj "bonusów").
        d["today_remaining_minutes"] = float(limit)
        return True

    def _reset_if_new_day(self):
        if self._broker_profile:
            return          # reset dnia robi broker przy odczycie/tyknięciu
        self._refresh()
        if self._data.get("today_date") != date.today().isoformat():
            self._mutate(self._ensure_day)

    def _apply_today_limit_from_weekly(self):
        """Aktualizuje TYLKO wartość referencyjną daily_limit_minutes (limit
        skonfigurowany dla dzisiejszego dnia tygodnia) - NIE rusza przy tym
        today_remaining_minutes. To, czy i jak zmiana limitu wpływa na już
        naliczony dziś pozostały czas, ustala wywołujący (patrz
        _reset_if_new_day - pełny reset; set_weekly_limits - korekta o
        różnicę)."""
        key = WEEKDAY_KEYS[date.today().weekday()]
        weekly = self.get_weekly_limits()
        limit = weekly.get(key, DEFAULT_CONFIG["base_daily_limit_minutes"])
        self._data["daily_limit_minutes"] = limit
        self._data["base_daily_limit_minutes"] = limit

    # ---- PIN i język: wspólne dla całego komputera ----------------------

    @staticmethod
    def validate_pin(pin: str) -> tuple:
        if not pin.isdigit():
            return False, "PIN musi zawierać tylko cyfry"
        if len(pin) != 4:
            return False, "PIN musi mieć dokładnie 4 cyfry"
        return True, ""

    def set_pin(self, pin: str):
        ok, _ = self.validate_pin(pin)
        if not ok:
            raise ValueError("Nieprawidłowy PIN")
        shared_settings.set_pin(pin)

    def verify_pin(self, pin: str) -> bool:
        return shared_settings.verify_pin(pin)

    def verify_pin_result(self, pin: str) -> tuple:
        """(ok, locked_for) - patrz shared_settings.verify_pin_result."""
        return shared_settings.verify_pin_result(pin)

    def has_pin(self) -> bool:
        return shared_settings.has_pin()

    def set_language(self, lang: str):
        shared_settings.set_language(lang)

    def get_language(self) -> str:
        return shared_settings.get_language()

    # ---- Rola (rodzic/dziecko): źródło prawdy = accounts_store ----------

    def get_role(self) -> str:
        if self.sid:
            acc = accounts_store.get_account(self.sid)
            if acc and acc.get("role") in ("parent", "child", "skipped"):
                return acc["role"]
        return self._data.get("role", "child")

    def set_role(self, role: str):
        if role not in ("child", "parent", "skipped"):
            raise ValueError("Nieprawidłowa rola: musi być 'child', 'parent' albo 'skipped'")
        if self._broker_profile:
            if self.sid:
                accounts_store.set_account(
                    self.sid, role, username=self.username,
                    display_name=self.get_display_name() or self.username,
                )
            self._broker_mutate("set_field", {"key": "role", "value": role})
            return
        self._mutate(lambda d: d.__setitem__("role", role))
        if self.sid:
            accounts_store.set_account(
                self.sid, role, username=self.username,
                display_name=self.get_display_name() or self.username,
            )

    def is_parent(self) -> bool:
        return self.get_role() == "parent"

    def is_child(self) -> bool:
        return self.get_role() == "child"

    def is_skipped(self) -> bool:
        return self.get_role() == "skipped"

    def get_display_name(self) -> str:
        if self.sid:
            acc = accounts_store.get_account(self.sid)
            if acc and acc.get("display_name"):
                return acc["display_name"]
        return self._data.get("display_name", "") or self.username

    def set_display_name(self, name: str):
        if self._broker_profile:
            if self.sid:
                accounts_store.set_account(
                    self.sid, self.get_role(), username=self.username, display_name=name
                )
            self._broker_mutate("set_field", {"key": "display_name", "value": name})
            return
        self._mutate(lambda d: d.__setitem__("display_name", name))
        if self.sid:
            accounts_store.set_account(
                self.sid, self.get_role(), username=self.username, display_name=name
            )

    # ---- Statystyki i limit czasu (per konto) ----------------------------

    def get_daily_limit_minutes(self) -> int:
        self._reset_if_new_day()
        return int(self._data.get("daily_limit_minutes", 0))

    def get_used_minutes(self) -> float:
        """Czysto informacyjna statystyka „ile minut zużyto dziś” (do
        wyświetlenia). NIE bierze udziału w wyliczaniu pozostałego czasu."""
        self._reset_if_new_day()
        return self._data.get("today_used_minutes", 0.0)

    def get_remaining_minutes(self) -> float:
        """Jedyne, bezpośrednio przechowywane źródło prawdy o pozostałym
        dziś czasie - patrz komentarz przy today_remaining_minutes w
        DEFAULT_CONFIG."""
        self._reset_if_new_day()
        return max(0.0, self._data.get("today_remaining_minutes", 0.0))

    def add_used_seconds(self, seconds: float):
        """Wołane co kilka sekund przez TimerEngine w trakcie aktywnej,
        niezablokowanej sesji - zmniejsza pozostały czas BEZPOŚREDNIO
        (i równolegle powiększa czysto informacyjny licznik zużytych minut,
        patrz get_used_minutes)."""
        if self._broker_profile:
            try:
                content = broker_client.profile_tick(seconds, sid=self.sid)
                self._broker_apply(content)
            except Exception as e:
                debug_log.log("config_manager:broker_profile_tick_failed", detail=str(e))
                self._data["today_remaining_minutes"] = 0.0
            return
        def _do(d):
            self._ensure_day(d)
            d["today_remaining_minutes"] = max(
                0.0, d.get("today_remaining_minutes", 0.0) - seconds / 60.0
            )
            d["today_used_minutes"] = d.get("today_used_minutes", 0.0) + seconds / 60.0
        self._mutate(_do)

    def add_extra_minutes(self, minutes: int):
        """Dodaje minuty BEZPOŚREDNIO do pozostałego czasu (today_remaining_minutes)
        - to jedyna wartość, jaką ta operacja rusza. Nazwa zachowana dla
        kompatybilności z resztą kodu (Appwrite, ekran blokady, Panel
        Rodzica) - patrz też alias add_minutes."""
        if self._broker_profile:
            self._broker_mutate("add_minutes", {"minutes": max(0, int(minutes))}, strict=True)
            return
        def _do(d):
            self._ensure_day(d)
            d["today_remaining_minutes"] = d.get("today_remaining_minutes", 0.0) + max(0, minutes)
            d["today_countdown_available"] = True
            # Dodanie czasu przez rodzica (panel, ekran blokady, chmura)
            # traktujemy jako NOWĄ sesję: +1 min z popupu 30->0 znowu jest
            # dostępne raz. Samo +1 min z popupu idzie przez use_one_minute()
            # i nie resetuje tej flagi.
            d["today_one_minute_used"] = False
        self._mutate(_do)

    # Bardziej opisowy alias tej samej operacji.
    add_minutes = add_extra_minutes

    def remove_minutes(self, minutes: int):
        """Odejmuje minuty BEZPOŚREDNIO od pozostałego czasu (nie schodzi
        poniżej zera). Żadnego osobnego „bonusu” do zdejmowania w
        pierwszej kolejności - to jedyna wartość, jaką ta operacja rusza."""
        if self._broker_profile:
            self._broker_mutate("remove_minutes", {"minutes": max(0, int(minutes))}, strict=True)
            return
        def _do(d):
            self._ensure_day(d)
            d["today_remaining_minutes"] = max(
                0.0, d.get("today_remaining_minutes", 0.0) - max(0, minutes)
            )
        self._mutate(_do)

    def zero_remaining(self):
        """Ustawia pozostały czas (get_remaining_minutes()) na dokładnie 0.
        Wołane zawsze, gdy ekran blokady (lock_overlay) się pojawia,
        niezależnie od przyczyny (koniec czasu, zdalna blokada rodzica,
        ręczna blokada) - tak, żeby czas dodany PÓŹNIEJ na ekranie blokady
        zawsze budował się od zera, a nie doklejał do jakiejś wcześniej
        zapamiętanej wartości."""
        if self._broker_profile:
            self._broker_mutate("zero_remaining", {})
            return
        def _do(d):
            self._ensure_day(d)
            d["today_remaining_minutes"] = 0.0
        self._mutate(_do)

    def is_countdown_available(self) -> bool:
        self._refresh()
        return self._data.get("today_countdown_available", True)

    def is_one_minute_used(self) -> bool:
        self._refresh()
        return bool(self._data.get("today_one_minute_used", False))

    def use_one_minute(self) -> bool:
        """Przycisk +1 min na odliczaniu 30->0: dodaje 1 minute i oznacza
        ja jako wykorzystana (raz na sesje/dzien). Zwraca True, gdy sie udalo.
        Flaga countdown_available zostaje ustawiona na True, zeby po
        uplywie tej dodatkowej minuty okienko 30->0 pokazalo sie jeszcze
        raz (juz bez przycisku +1 min), a dopiero potem ekran blokady."""
        if self._broker_profile:
            before = bool(self._data.get("today_one_minute_used", False))
            ok = self._broker_mutate("use_one_minute", {})
            used = bool(self._data.get("today_one_minute_used", False))
            return bool(ok and (not before) and used)
        result = {"ok": False}

        def _do(d):
            self._ensure_day(d)
            if d.get("today_one_minute_used", False):
                return
            d["today_remaining_minutes"] = float(
                d.get("today_remaining_minutes", 0.0) or 0.0) + 1.0
            d["today_one_minute_used"] = True
            # Po tej dodatkowej minucie odliczanie 30->0 ma pokazac sie
            # jeszcze raz (juz bez przycisku +1 min) - inaczej dziecko
            # dostawalo ekran blokady bez timera i z dzwonkiem.
            d["today_countdown_available"] = True
            result["ok"] = True

        self._mutate(_do)
        return result["ok"]

    def set_countdown_available(self, value: bool):
        if self._broker_profile:
            self._broker_mutate("set_countdown", {"value": bool(value)})
            return
        self._mutate(lambda d: d.__setitem__("today_countdown_available", value))

    def set_daily_limit(self, minutes: int):
        """Ustawia limit DZISIEJSZEGO dnia tygodnia (aktualizuje też
        weekly_limits dla dzisiejszego klucza). Zachowane dla kompatybilności
        wstecznej (np. stare komendy Appwrite) - do ustawiania limitów dla
        wszystkich/wybranych dni tygodnia użyj set_weekly_limits()."""
        minutes = max(0, int(minutes))
        key = WEEKDAY_KEYS[date.today().weekday()]
        self.set_weekly_limits({key: minutes})

    # ---- Limity per dzień tygodnia ---------------------------------------

    def get_weekly_limits(self) -> dict:
        """Zwraca słownik {dzień_tygodnia: limit_w_minutach} dla wszystkich
        7 dni, uzupełniając brakujące klucze wartością domyślną."""
        weekly = dict(self._data.get("weekly_limits") or {})
        fallback = self._data.get(
            "base_daily_limit_minutes", DEFAULT_CONFIG["base_daily_limit_minutes"]
        )
        return {day: int(weekly.get(day, fallback)) for day in WEEKDAY_KEYS}

    def set_weekly_limits(self, limits: dict):
        """Ustawia limity dla podanych dni tygodnia (można podać tylko część
        dni - pozostałe zostają bez zmian). Jeśli wśród nich jest dzisiejszy
        dzień, natychmiast przelicza też bieżący daily_limit_minutes, i
        koryguje dzisiejszy pozostały czas o RÓŻNICĘ starego i nowego
        limitu (np. rodzic wydłuża dzisiejszy limit o 30 minut -> dziecko
        dostaje +30 minut do pozostałego czasu, zamiast tracić już
        wykorzystany dziś czas przy pełnym resecie do nowej wartości)."""
        if self._broker_profile:
            self._broker_mutate("set_weekly_limits", {"limits": dict(limits or {})}, strict=True)
            return
        def _do(d):
            self._ensure_day(d)
            weekly = self._weekly_from(d)
            for day, minutes in (limits or {}).items():
                if day not in WEEKDAY_KEYS:
                    continue
                try:
                    weekly[day] = max(0, int(minutes))
                except (TypeError, ValueError):
                    continue
            d["weekly_limits"] = weekly

            old_limit = d.get("daily_limit_minutes", 0)
            self._apply_today_limit_from_weekly()
            new_limit = d.get("daily_limit_minutes", 0)
            delta = new_limit - old_limit
            if delta:
                d["today_remaining_minutes"] = max(
                    0.0, d.get("today_remaining_minutes", 0.0) + delta
                )
        self._mutate(_do)

    def _weekly_from(self, d):
        weekly = dict(d.get("weekly_limits") or {})
        fallback = d.get("base_daily_limit_minutes", DEFAULT_CONFIG["base_daily_limit_minutes"])
        return {day: int(weekly.get(day, fallback)) for day in WEEKDAY_KEYS}

    def get(self, key, default=None):
        self._refresh()
        return self._data.get(key, default)

    def set(self, key, value):
        if self._broker_profile:
            _priv = ("active", "warning_sounds", "game_processes", "schedule",
                     "base_daily_limit_minutes", "display_name", "role")
            if key in _priv:
                self._broker_mutate("set_field", {"key": key, "value": value})
            else:
                debug_log.log("config_manager:broker_set_ignored", detail="klucz=%s" % key)
            return
        self._mutate(lambda d: d.__setitem__(key, value))

    def is_active(self) -> bool:
        self._refresh()
        return self._data.get("active", True)

    def get_game_processes(self) -> list:
        self._refresh()
        return [p.lower() for p in self._data.get("game_processes", [])]
