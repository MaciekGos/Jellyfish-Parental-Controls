
import time
import ctypes
import threading
import os
import sys
from datetime import datetime
import lang
import paths
import windows_accounts
import debug_log

STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_BLOCKED = "blocked"
STATE_INACTIVE = "inactive"

class TimerEngine:
    def __init__(self, config, overlay, game_detector):
        self.config = config
        self.overlay = overlay
        self.game_detector = game_detector

        self._state = STATE_RUNNING
        self._lock = threading.Lock()

        self._warned_15min = False
        self._warned_2min = False
        self._warned_end = False
        self._escape_sent = False

        self._tick_interval = 1.0
        self._remote_lock_overlay = None
        self._countdown_toast = None
        self._sound_lock = threading.Lock()
        self._mixer_ready = False
        # Znacznik „pokolenia” dźwięku: każde stop_sound() podbija go, a
        # odtwarzający wątek co 100 ms porównuje swój znacznik z bieżącym i
        # przerywa grę, gdy się różnią (patrz _play_sound_sync).
        self._sound_token = 0
        # Znacznik „pokolenia” sekwencji końca czasu (30→0 + blokada). Każde
        # reset_warnings() (np. po dodaniu czasu) go podbija, więc sekwencja
        # wystartowana wcześniej wie, że jest już nieaktualna (patrz
        # _end_sequence) - także wtedy, gdy czas dodano, zanim pojawiło się
        # okienko odliczania.
        self._end_generation = 0

    def get_state(self) -> str:
        return self._state

    def set_paused(self, paused: bool):
        with self._lock:
            if paused:
                self._state = STATE_PAUSED
            else:
                # Nie zdejmuj pauzy, gdy trwa zdalna blokada rodzica.
                # Wcześniej spóźniony callback „Wznów” ze starego overlayu
                # pauzy mógł wznowić licznik pod aktywnym ekranem blokady.
                if (self._state == STATE_PAUSED
                        and self._remote_lock_overlay is None):
                    self._state = STATE_RUNNING

    def remote_lock(self):

        if not self.config.is_child():
            # Konto rodzica (i pominięte) nigdy nie jest blokowane.
            return
        if self._remote_lock_overlay is not None:
            return
        # Zamknij ekran pauzy (jeśli jest), zanim pokażemy ekran blokady;
        # inaczej oba okna walczą o grab_set/fokus, a kiosk może zostać
        # zdjęty przez zamykającą się pauzę.
        try:
            from pause_overlay import close_active_pause
            close_active_pause()
        except Exception:
            pass
        from lock_overlay import LockOverlay
        # Naprawa: gdy komputer zostaje zablokowany zdalnie przez rodzica,
        # pozostały czas MUSI natychmiast spaść do 0 - inaczej dziecko mogłoby
        # dopisać czas na ekranie blokady na wierzch wcześniej naliczonego,
        # niewykorzystanego jeszcze limitu.
        overlay = LockOverlay(self.config, on_unlock_callback=None)
        # Ustaw znacznik PRZED zmianą stanu, żeby spóźniony callback pauzy
        # nie wznowił licznika w trakcie pokazywania ekranu blokady.
        self._remote_lock_overlay = overlay
        self.config.zero_remaining()
        self.set_paused(True)

        # Jeśli remote_unlock() zdążył zadziałać w trakcie powyższych
        # operacji, nie zostawiaj licznika zatrzymanego bez overlayu.
        if self._remote_lock_overlay is None:
            self.set_paused(False)
            return

        def on_unlock():
            self._remote_lock_overlay = None
            self.set_paused(False)
            try:
                import appwrite_client
                device_id, role, _ = appwrite_client._current_identity()
                appwrite_client.send_command_to_device(device_id, {"device_locked": False})
            except Exception:
                pass

        overlay.on_unlock_callback = on_unlock
        threading.Thread(target=overlay.show, daemon=True).start()

    def remote_unlock(self):

        if self._remote_lock_overlay is not None:
            overlay = self._remote_lock_overlay
            self._remote_lock_overlay = None
            # Zamknięcie okna MUSI iść przez wątek Tk - remote_unlock()
            # przychodzi z wątku sieciowego. Ustawiamy też flagę, żeby
            # spóźniony show() nie zdążył zbudować okna po odblokowaniu.
            overlay._closed = True
            try:
                import tk_manager
                tk_manager.schedule(overlay._close)
            except Exception:
                overlay._close()
            self.set_paused(False)

    def reset_warnings(self):

        remaining = self.config.get_remaining_minutes()
        if remaining > 15:
            self._warned_15min = False
        if remaining > 2:
            self._warned_2min = False
        self._warned_end = False
        self._escape_sent = False
        if self._state == STATE_BLOCKED:
            self._state = STATE_RUNNING

        # NAPRAWA: po dodaniu czasu odliczanie 30→0 było anulowane, ale
        # dźwięk alarmu (dzwonek.mp3), który już leciał w osobnym wątku, grał
        # dalej do końca. Teraz unieważniamy bieżącą sekwencję końca czasu i
        # od razu zatrzymujemy każdy dźwięk.
        self._end_generation += 1
        self.stop_sound()

        if self._countdown_toast is not None:
            self._countdown_toast.cancel()
            self._countdown_toast = None

    def stop_sound(self):
        """Natychmiast przerywa odtwarzany dźwięk (alarm końca czasu albo
        ostrzeżenie) i unieważnia dźwięki, które dopiero mają ruszyć."""
        self._sound_token += 1
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
        except Exception:
            pass

    def run(self):
        first_tick = True
        startup_check = True
        while True:
            if not first_tick:
                time.sleep(self._tick_interval)
            first_tick = False

            if not self.config.is_active():
                self._state = STATE_INACTIVE
                continue

            # NAPRAWA: czas był odliczany (i leciały powiadomienia o 15 i 2
            # minutach) także na koncie, które już NIE jest dzieckiem -
            # po zmianie roli na rodzica albo "pominięty" pętla dalej
            # naliczała zużyty czas, bo sprawdzała tylko flagę "active",
            # a nie rolę konta. Teraz czas liczy się WYŁĄCZNIE na koncie z
            # rolą "dziecko". Rola jest odczytywana na żywo (z krótkim
            # cache), więc zmiana roli z Panelu Rodzica działa od razu,
            # bez restartu programu.
            if not self._counts_time():
                continue

            with self._lock:
                state_now = self._state
            if state_now == STATE_BLOCKED:
                # Czas dodany z zewnatrz (rodzic/Appwrite) albo po "+1 min":
                # anuluj odliczanie 30->0 i wroc do normalnego liczenia.
                try:
                    rem_now = self.config.get_remaining_minutes()
                except Exception:
                    rem_now = 0.0
                if rem_now > 0:
                    self.reset_warnings()
                else:
                    continue
            elif state_now != STATE_RUNNING:
                continue

            if not windows_accounts.is_session_active():
                # Ta sesja Windows (ten profil) działa aktualnie tylko w tle
                # - np. inny użytkownik jest zalogowany na pierwszym planie
                # przez Szybkie przełączanie użytkowników. Nie liczymy
                # czasu, dopóki to nie jest profil faktycznie widoczny na
                # ekranie - inaczej czas upływałby jednocześnie na
                # WSZYSTKICH zalogowanych profilach dzieci naraz.
                continue

            if not windows_accounts.is_user_logged_on():
                # EKRAN LOGOWANIA: aplikacja startuje z systemem, więc
                # działa jeszcze przed zalogowaniem dziecka. Sesja konsoli
                # jest wtedy WTSActive, ale nikt nie jest zalogowany -
                # wcześniej licznik naliczał i rozliczał wtedy czas.
                # Teraz aplikacja działa dalej, ale licznik stoi do
                # momentu zalogowania dziecka (patrz
                # windows_accounts.is_user_logged_on).
                if not getattr(self, "_logon_gate_logged", False):
                    self._logon_gate_logged = True
                    debug_log.log(
                        "timer_engine.logon_gate",
                        detail="licznik wstrzymany do zalogowania dziecka",
                    )
                continue
            self._logon_gate_logged = False

            self.config.add_used_seconds(self._tick_interval)
            remaining = self.config.get_remaining_minutes()

            if startup_check and remaining <= 0 and not self.config.is_parent():
                startup_check = False
                self._warned_end = True
                self._warned_15min = True
                self._warned_2min = True
                self._state = STATE_BLOCKED
                # Nie pomijamy odliczania 30->0: jesli jest jeszcze dostepne
                # (pierwszy koniec czasu w tej sesji), ma sie pokazac tak
                # samo jak przy normalnym wyczerpaniu limitu. Flaga
                # countdown_available i tak zostanie zapisana jako False
                # przed pokazaniem okna, wiec kolejny restart nie powtorzy
                # odliczania.
                self._trigger_end()
                continue
            startup_check = False

            self._check_warnings(remaining)

    def _counts_time(self) -> bool:
        now = time.monotonic()
        if now - getattr(self, "_role_checked_at", -999.0) >= 5.0:
            self._role_checked_at = now
            try:
                self._role_is_child = (self.config.get_role() == "child")
            except Exception:
                # Nie umiemy odczytać roli (np. chwilowy błąd brokera) -
                # zostaje ostatnia znana wartość (domyślnie: dziecko,
                # czyli bezpieczniej z punktu widzenia kontroli).
                self._role_is_child = getattr(self, "_role_is_child", True)
        return self._role_is_child

    def _check_warnings(self, remaining: float):

        if remaining <= 0:
            if not self._warned_end:
                self._warned_end = True
                self._warned_15min = True
                self._warned_2min = True
                if self.config.is_parent():
                    # Konto rodzica: widzi te same statystyki co dziecko,
                    # ale komputer nigdy nie zostaje zablokowany.
                    self._state = STATE_RUNNING
                else:
                    self._state = STATE_BLOCKED
                    self._trigger_end()
            return

        if remaining <= 2.0 and not self._warned_2min:
            self._warned_2min = True
            self._warned_15min = True
            self.overlay.show_warning(
                lang.t('warn_2min'),
                color="#ef4444",
                duration=10,
                icon="warning"
            )
            self._play_sound("warn")
            return

        if remaining <= 15.0 and not self._warned_15min:
            self._warned_15min = True
            self.overlay.show_warning(
                lang.t('warn_15min'),
                color="#f59e0b",
                duration=8,
                icon="bell-ringing"
            )
            self._play_sound("warn")

    def _send_escape_to_game(self):
        game = self.game_detector.get_running_game()
        if game:
            self.game_detector.send_escape(game)

    def _add_one_minute(self):
        """Przycisk +1 min na odliczaniu 30→0: dodaje minutę do pozostałego
        czasu (raz na sesję/dzień). Po upływie tej minuty okienko 30→0
        pojawia się jeszcze raz, ale już bez przycisku +1 min, a potem
        ekran blokady."""
        used = False
        try:
            used = bool(self.config.use_one_minute())
        except Exception as e:
            debug_log.log("timer_engine.add_one_minute_error", detail=str(e))
        if not used:
            # Minuty nie dodano (np. już wykorzystana) - odliczanie już się
            # zamknęło, więc od razu pokaż ekran blokady zamiast zostawiać
            # stan "blocked" bez żadnego okna.
            try:
                self._trigger_end(skip_countdown=True)
            except Exception:
                pass
            return
        self.reset_warnings()
        try:
            import appwrite_client
            appwrite_client.push_state_now(self.config)
        except Exception:
            pass

    def _trigger_end(self, skip_countdown=False):

        self.config.zero_remaining()
        gen = self._end_generation
        threading.Thread(target=self._end_sequence, args=(gen, skip_countdown), daemon=True).start()

    def _end_sequence(self, gen=None, skip_countdown=False):
        if gen is None:
            gen = self._end_generation

        def stale() -> bool:
            # Sekwencja jest nieaktualna, gdy w międzyczasie dodano czas
            # (reset_warnings podbił pokolenie) albo na koncie znów jest czas.
            return gen != self._end_generation or self.config.get_remaining_minutes() > 0

        if stale():
            return

        # Gdy ekran blokady juz jest pokazany (np. "Zablokuj teraz" z panelu,
        # blokada zdalna albo reczna), odliczanie 30->0 nie ma sensu i
        # "wyskakiwalo" nad juz zablokowanym ekranem. Pomijamy je i tylko
        # podnosimy istniejacy ekran blokady do przodu.
        if not skip_countdown:
            try:
                from lock_overlay import LockOverlay
                if LockOverlay._active is not None:
                    skip_countdown = True
            except Exception:
                pass

        countdown_available = (self.config.is_countdown_available()
                               and not skip_countdown)
        if countdown_available:
            # Dzwonek konca czasu gra tylko razem z odliczaniem 30->0.
            # Wczesniej gral takze przy bezposredniej blokadzie (np. po
            # restarcie z juz wykorzystanym odliczaniem), co wygladalo jak
            # "ekran blokady bez timera i dzwonek".
            self._play_sound("end")

        if countdown_available:
            # NAPRAWA: oznaczamy odliczanie jako wykorzystane ZANIM okno
            # 30→0 w ogóle się pojawi. Wcześniej flaga była zapisywana
            # dopiero po zakończeniu odliczania, więc jeśli dziecko
            # wyłączyło komputer w trakcie tych 30 sekund, po restarcie
            # plik nadal mówił „countdown dostępny” i timer pokazywał się
            # kolejny raz. Teraz przerwanie zasilania w dowolnym momencie
            # odliczania zostawia trwały ślad, a następne uruchomienie
            # przechodzi od razu do ekranu blokady. Dodanie czasu przez
            # rodzica (add_extra_minutes) ponownie ustawia flagę na True.
            from countdown_window import CountdownToast
            try:
                allow_one_minute = not self.config.is_one_minute_used()
            except Exception:
                allow_one_minute = True
            toast = CountdownToast(
                30,
                on_escape=self._send_escape_to_game,
                on_add_minute=(self._add_one_minute if allow_one_minute else None),
            )
            self._countdown_toast = toast
            if stale():
                # Czas dodano w ułamku sekundy między sprawdzeniem a
                # utworzeniem okienka - nie pokazujemy go wcale. Dodanie
                # czasu i tak przywróciło flagę w add_extra_minutes().
                toast.cancel()
                self._countdown_toast = None
                self.stop_sound()
                return
            # Dopiero teraz, tuż przed pokazaniem okna, zapisujemy trwały
            # ślad. Dzięki temu zapis flagi nie nadpisze dodania czasu,
            # które nastąpiło w powyższym wyścigu.
            self.config.set_countdown_available(False)
            if stale():
                # Czas dodano dokładnie między sprawdzeniem a zapisem -
                # add_extra_minutes() już ustawiło flagę z powrotem na True,
                # więc nie pokazujemy odliczania.
                toast.cancel()
                self._countdown_toast = None
                self.stop_sound()
                return
            toast.show_blocking()
            self._countdown_toast = None

            if toast._cancelled or stale():
                self.stop_sound()
                return
        else:
            self._send_escape_to_game()

        if stale():
            self.stop_sound()
            return

        self._send_escape_to_game()
        self._show_lock_overlay()

    def _show_lock_overlay(self):

        try:
            from pause_overlay import close_active_pause
            close_active_pause()
        except Exception:
            pass
        from lock_overlay import show_lock_overlay

        def on_unlock():
            # NAPRAWA: LockOverlay (ekran blokady) już sam dopisuje minuty
            # wpisane przez rodzica na ekranie (self.config.add_extra_minutes)
            # w momencie zatwierdzenia odblokowania. Wcześniej ten callback
            # DODATKOWO doklejał tu na sztywno kolejne 30 minut, więc
            # faktycznie dodawano (wpisana wartość + 30) zamiast samej
            # wpisanej wartości.
            self.reset_warnings()

        show_lock_overlay(self.config, on_unlock_callback=on_unlock)

    def _play_sound(self, kind: str):

        token = self._sound_token
        threading.Thread(target=self._play_sound_sync, args=(kind, token), daemon=True).start()

    def _beep_fallback(self, kind: str, token=None):
        """Awaryjny dźwięk, gdy pygame nie potrafi odtworzyć pliku.

        NAPRAWA (Arch/Linux): wcześniej był tu wyłącznie `winsound`, więc na
        Linuxie ImportError był połykany i ostrzeżenia o czasie oraz dzwonek
        odliczania 30→0 nie wydawały żadnego dźwięku, mimo że pliki MP3 są
        w assets/. Teraz na Linuxie gramy ten sam plik systemowym
        odtwarzaczem (pw-play/paplay/ffplay/mpv), a gdy kodeka MP3 nie ma -
        generowanym sygnałem WAV.
        """
        def stopped():
            return token is not None and token != self._sound_token

        if sys.platform == "win32":
            import winsound
            if kind == "end":
                for _ in range(3):
                    if stopped():
                        return
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    time.sleep(0.5)
            else:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            return

        try:
            import notify_sound
            if notify_sound.warning_sound(should_stop=stopped, kind=kind):
                return
        except Exception as e:
            debug_log.log("timer_engine._beep_fallback", detail=str(e))

    def _play_sound_sync(self, kind: str, token=None):
        # NAPRAWA: jeśli pygame.mixer rzucał wyjątek (np. brak/zła wersja
        # DLL SDL2 w spakowanym .exe, urządzenie audio zajęte, mixer.init()
        # nieudany) - poprzednia wersja tylko robiła `print(...)`, co w
        # oknowej (nie-konsolowej) apce leci donikąd, i na tym się kończyło:
        # ŻADEN dźwięk się nie odtwarzał, mimo że oba pliki .mp3 są w
        # folderze assets/. Fallback na winsound.MessageBeep działał
        # WCZEŚNIEJ tylko wtedy, gdy plik w ogóle nie istniał - teraz działa
        # też wtedy, gdy plik istnieje, ale pygame nie potrafi go odtworzyć,
        # więc coś zawsze słychać, i błąd trafia do debug_log zamiast ginąć.
        #
        # Blokada (self._sound_lock): dwa nakładające się wywołania (np. po
        # restarcie procesu tuż po zakończeniu limitu czasu, patrz
        # watchdog_app._tick) odtwarzały dźwięk "end" współbieżnie z dwóch
        # wątków na współdzielonym pygame.mixer.music (jeden globalny kanał)
        # - stąd zgłoszenia o dźwięku granym "z jakiegoś powodu 2 razy".
        # Druga, nakładająca się próba jest tu po prostu pomijana.
        if token is None:
            token = self._sound_token
        if not self._sound_lock.acquire(blocking=False):
            return
        try:
            if token != self._sound_token:
                return  # dźwięk unieważniony, zanim zdążył ruszyć
            assets = paths.ASSETS_DIR
            path = os.path.join(assets, "dzwonek.mp3" if kind == "end" else "warn.mp3")

            if not os.path.exists(path):
                self._beep_fallback(kind, token)
                return

            try:
                import pygame
                if not self._mixer_ready:
                    self._init_mixer(pygame)
                pygame.mixer.music.load(path)
                if token != self._sound_token:
                    return
                pygame.mixer.music.play()
                # NAPRAWA (Arch): mixer potrafi "przyjąć" play() bez
                # wyjątku, ale nic nie gra (zły backend/urządzenie audio).
                # Krótko sprawdzamy, czy dźwięk faktycznie leci - jeśli
                # nie, lecimy do fallbacku zamiast kończyć w ciszy.
                time.sleep(0.15)
                if not pygame.mixer.music.get_busy():
                    raise RuntimeError(
                        "pygame.mixer nie odtwarza pliku "
                        "(brak dzialajacego urzadzenia audio?)")
                while pygame.mixer.music.get_busy():
                    if token != self._sound_token:
                        pygame.mixer.music.stop()
                        break
                    time.sleep(0.1)
            except Exception as e:
                debug_log.log("timer_engine._play_sound_sync",
                               detail=f"pygame nie odtworzyło {path!r}: {e}")
                try:
                    self._beep_fallback(kind, token)
                except Exception:
                    pass
        finally:
            self._sound_lock.release()

    def _init_mixer(self, pygame):
        # NAPRAWA: `pygame.mixer.init()` bez argumentow wybiera domyslny
        # sterownik audio SDL2 (zwykle "wasapi" na Windows 10/11). JellyfishPC
        # uruchamiany jest jednak przez JellyfishWatchdog na tokenie SYSTEM
        # "przesunietym" do sesji rodzica/dziecka (patrz watchdog_app.py) -
        # w takim ukladzie WASAPI potrafi zainicjalizowac sie BEZ ZADNEGO
        # wyjatku (pygame.mixer.init() sie nie wywala, get_busy() zwraca
        # True), a mimo to nie uslyszymy nic, bo proces nie jest w pelni
        # "widoczny" dla audio session tej sesji tak jak zwykla aplikacja
        # uzytkownika. Dlatego NIE polegamy tylko na zlapaniu wyjatku - przy
        # pierwszej inicjalizacji probujemy po kolei kilku starszych,
        # bardziej "grubo ciosanych" sterownikow SDL2, o ktorych wiadomo, ze
        # radza sobie lepiej w tym konkretnym, nietypowym scenariuszu
        # (proces SYSTEM grajacy dzwiek w cudzej sesji), zanim oddamy sie
        # domyslnemu wyborowi SDL-a.
        candidates = ["directsound", "winmm", None]  # None = domyslny wybor SDL2
        if sys.platform != "win32":
            # Linux/Arch: sterowniki Windows nie istnieją, a próbowanie ich
            # tylko opóźnia start i zaśmieca log. Kolejność: domyślny wybór
            # SDL2 (PulseAudio/PipeWire), potem jawne backendy - przydatne,
            # gdy proces startuje z usługi i nie widzi domyślnego urządzenia.
            candidates = [None, "pulseaudio", "pipewire", "alsa"]
        last_err = None
        for driver in candidates:
            try:
                pygame.mixer.quit()
            except Exception:
                pass
            if driver:
                os.environ["SDL_AUDIODRIVER"] = driver
            else:
                os.environ.pop("SDL_AUDIODRIVER", None)
            try:
                pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
                self._mixer_ready = True
                debug_log.log("timer_engine._init_mixer",
                               detail=f"pygame.mixer zainicjalizowany, sterownik={driver or 'domyslny'}")
                return
            except Exception as e:
                last_err = e
                continue
        if last_err:
            raise last_err

    def get_remaining_str(self) -> str:
        remaining = self.config.get_remaining_minutes()
        total_sec = int(remaining * 60)
        hours = total_sec // 3600
        minutes = (total_sec % 3600) // 60
        seconds = total_sec % 60
        if hours > 0:
            return f"{hours}h {minutes:02d}m"
        return f"{minutes}m {seconds:02d}s"
