"""
startup.py - etapowe (progresywne) uruchamianie JellyfishPC.

Zasada: NAJPIERW to, bez czego aplikacja nie moze zyc (mutex, DPI,
konfiguracja, timer, ikona w zasobniku), a DOPIERO POTEM - juz w tle, po
pokazaniu ikony - wszystko, co nie jest potrzebne w pierwszej sekundzie
(synchronizacja z Appwrite, sprawdzanie aktualizacji, Realtime).

Dzieki temu uzytkownik widzi ikone w zasobniku praktycznie od razu, zamiast
czekac kilka sekund na pelne wczytanie wszystkich modulow.
"""

import os
import sys
import threading
import traceback


def _set_label(early, text):
    if early is None:
        return
    try:
        early.set_label(text)
    except Exception:
        pass


def _stop_early(early):
    if early is None:
        return
    try:
        early.stop()
    except Exception:
        pass


def _background_bootstrap(config, timer, tray):
    """Ciezki start w TLE - dopiero PO pokazaniu ikony.

    Wczesniej te importy (appwrite_client ~150 ms, updater ~90 ms) i cala
    ich inicjalizacja blokowaly pojawienie sie ikony. Teraz ikona juz jest,
    a uzytkownik dostaje menu natychmiast - synchronizacja dogania w tle.
    """
    # Rozgrzewamy wątek Tk w tle, żeby ekran blokady (pojawia się od razu po
    # wyczerpaniu czasu) nie czekał na pierwsze tk.Tk() w krytycznej chwili.
    try:
        import tk_manager
        tk_manager._ensure()
    except Exception:
        pass
    try:
        import appwrite_client
        appwrite_client.start_sync(config, timer)
        if config.is_parent():
            def _notify(title, message):
                icon = getattr(tray, "_icon", None)
                if icon is not None:
                    icon.notify(message, title)
            appwrite_client.set_alert_handler(_notify)
    except Exception as e:
        try:
            import debug_log
            debug_log.log("startup/appwrite", e)
        except Exception:
            pass
    try:
        import updater
        updater.start_background_update_check()
    except Exception as e:
        try:
            import debug_log
            debug_log.log("startup/updater", e)
        except Exception:
            pass


def run(early=None, emergency_log=None):
    """Etapowy start aplikacji. Blokuje sie dopiero na tray.run()."""
    log = emergency_log or (lambda ctx, exc: None)

    # --- ETAP 1: moduly krytyczne (bez nich nie ma czego pokazac) ---------
    _set_label(early, "Wczytywanie konfiguracji...")
    try:
        from config_manager import ConfigManager
        from timer_engine import TimerEngine
        from overlay import OverlayManager
        from game_detector import GameDetector
        import lang
        import shared_settings
        import windows_accounts
        import accounts_store
    except Exception as _import_exc:
        log("startup_import_failed", _import_exc)
        _show_missing_package(_import_exc)
        sys.exit(1)

    import tk_manager

    # Siatka bezpieczenstwa: gdyby poprzednie uruchomienie zakonczylo sie
    # awaryjnie w trakcie ekranu blokady (kiosk_block.hide_taskbar() bez
    # pary show_taskbar()), pasek zadan zostalby trwale ukryty.
    try:
        import kiosk_block
        kiosk_block.show_taskbar()
    except Exception:
        pass

    sid = windows_accounts.get_current_sid()

    # --- ETAP 2: kreator (tylko gdy naprawde trzeba) -----------------------
    if not shared_settings.is_onboarding_done():
        _set_label(early, "Kreator konfiguracji...")
        result = None
        # Kreator Electrona jest teraz kreatorem startowym. Tkinter uruchamiamy
        # WYŁĄCZNIE jako awaryjne wyjście, gdy w instalacji nie ma Electrona -
        # wcześniej ten kod zawsze odpalał Pythona, nawet gdy Electron był
        # dostępny (i nigdy nie ustawiał flagi ukończenia po kreatorze
        # Electrona, więc kreator wracał przy każdym starcie).
        used_electron = False
        try:
            import electron_panel
            if electron_panel.is_available():
                used_electron = electron_panel.open_onboarding(wait=True)
        except Exception as e:
            try:
                import debug_log
                debug_log.log("startup/electron_onboarding", e)
            except Exception:
                pass
        if used_electron:
            result = {
                "language": shared_settings.get_default_language(),
                "completed": shared_settings.is_onboarding_done(),
            }
        else:
            tk_manager._ensure()
            from onboarding import run_onboarding
            temp_config = ConfigManager()
            result = run_onboarding(temp_config)
        lang.set_lang(result["language"])
        shared_settings.set_language(result["language"])
        if result.get("completed"):
            shared_settings.set_onboarding_done(True)
        else:
            # Rodzic wyszedl z kreatora: zostawiamy wylacznie tray z opcja
            # wznowienia konfiguracji. Timer i synchronizacja nie powinny
            # dzialac na nieprzypisanym koncie.
            _set_label(early, "Konfiguracja niepelna...")
            config = ConfigManager()
            # Uwaga: alias jest tu KONIECZNY. Import samej nazwy TrayApp
            # wewnatrz funkcji czynilby ja zmienna lokalna calego run(),
            # a po ukonczeniu kreatora ta galaz sie nie wykonuje - wtedy
            # ETAP 4 rzucal UnboundLocalError ("cannot access local variable
            # 'TrayApp'...") i proces znikal razem z ikona w zasobniku.
            from tray_app import TrayApp as _SetupTrayApp
            tray = _SetupTrayApp(config, None, None, setup_incomplete=True)
            _stop_early(early)
            tray.run()
            sys.exit(2)
    elif sid and accounts_store.get_account(sid) is None:
        _set_label(early, "Przypisywanie konta...")
        tk_manager._ensure()
        from onboarding import run_quick_account_assign
        run_quick_account_assign(sid, windows_accounts.get_current_username())

    # --- ETAP 3: silnik timera + nakladki (to musi dzialac od razu) ------
    _set_label(early, "Uruchamianie kontroli czasu...")
    config = ConfigManager()
    lang.set_lang(config.get_language())

    overlay = OverlayManager()
    game_detector = GameDetector(config)
    timer = TimerEngine(config, overlay, game_detector)
    overlay.set_deps(config, timer)

    threading.Thread(target=timer.run, daemon=True, name="timer").start()

    # --- ETAP 4: ikona w zasobniku (pelne menu) ---------------------------
    _set_label(early, "Uruchamianie panelu...")
    from tray_app import TrayApp
    tray = TrayApp(config, timer, overlay)

    # Windows+L: obserwujemy skrót na koncie dziecka, żeby po odblokowaniu
    # systemowego ekranu pokazać ekran blokady Jellyfish (patrz
    # kiosk_block.set_win_l_callback / TrayApp._winl_lock).
    if config.is_child():
        try:
            import kiosk_block
            kiosk_block.set_win_l_callback(tray._winl_lock)
        except Exception as e:
            try:
                import debug_log
                debug_log.log("startup/winl", e)
            except Exception:
                pass

    # Lokalne polecenia z panelu Electrona (ipc_backend to osobny proces,
    # dziecko panelu). Dzieki temu "Zablokuj teraz" powstaje w TYM procesie,
    # co timer i pauza: timer jest wtedy poprawnie pauzowany, a odliczanie
    # 30->0 nie wyskakuje nad juz zablokowanym ekranem. Dodawanie/odejmowanie
    # czasu tez idzie tutaj, zeby timer od razu widzial nowa wartosc.
    try:
        import control_ipc

        def _require_control_pin(params):
            pin = str((params or {}).get("pin") or "").strip()
            if not pin:
                raise PermissionError("Wymagany PIN rodzica")
            try:
                ok, locked = shared_settings.verify_pin_result(pin)
            except Exception:
                ok, locked = False, 0
            if not ok:
                if locked:
                    raise PermissionError(
                        "Za duzo blednych prob PIN - odczekaj %d s" % int(locked))
                raise PermissionError("Nieprawidlowy PIN")

        def _control_minutes(params, add):
            _require_control_pin(params)
            try:
                minutes = int((params or {}).get("minutes") or 0)
            except Exception:
                minutes = 0
            if minutes <= 0:
                raise ValueError("Nieprawidlowa liczba minut")
            if add:
                config.add_extra_minutes(minutes)
            else:
                config.remove_minutes(minutes)
            try:
                timer.reset_warnings()
            except Exception:
                pass
            try:
                import appwrite_client
                appwrite_client.push_state_now(config)
            except Exception:
                pass
            return config.get_remaining_minutes()

        def _control_lock_now(params=None):
            _require_control_pin(params)
            return tray.lock_now()

        control_ipc.start_server({
            "lock_now": _control_lock_now,
            "add_minutes": lambda params=None: _control_minutes(params, True),
            "remove_minutes": lambda params=None: _control_minutes(params, False),
        })
    except Exception as e:
        try:
            import debug_log
            debug_log.log("startup/control_ipc", e)
        except Exception:
            pass

    # --- ETAP 5: wszystko pozostale W TLE ---------------------------------
    threading.Thread(
        target=_background_bootstrap, args=(config, timer, tray),
        daemon=True, name="bootstrap").start()

    _stop_early(early)
    tray.run()

    # Petla ikony w zasobniku zakonczyla sie SAMA Z SIEBIE (nie powinna
    # nigdy - zwykle oznacza to, ze backend pystray stracil swoje okno
    # komunikatow). Zostawiamy slad i konczymy kodem != 0, zeby Watchdog
    # wiedzial, ze ma te instancje wskrzesic.
    try:
        import debug_log
        debug_log.log("tray_run_returned_unexpectedly",
                      RuntimeError("petla pystray zakonczyla sie bez wyjatku"))
    except Exception:
        pass
    sys.exit(2)


def _show_missing_package(exc):
    try:
        import ctypes
        if isinstance(exc, ModuleNotFoundError):
            missing = getattr(exc, "name", str(exc))
            ctypes.windll.user32.MessageBoxW(
                0,
                "Brakuje wymaganego pakietu Pythona: %s\n\n"
                "Najczestsza przyczyna: instalator (install.bat) uruchomiono "
                "bez uprawnien administratora, przez co pakiety trafily "
                "tylko do jednego konta uzytkownika, a nie sa widoczne dla "
                "wszystkich kont na tym komputerze (w tym dla zadania "
                "autostartu dzialajacego jako SYSTEM).\n\n"
                "Uruchom install.bat jako Administrator." % missing,
                "Jellyfish Parental Controls - brak pakietu",
                0x30,
            )
    except Exception:
        pass
