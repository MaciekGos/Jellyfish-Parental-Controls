"""
debug_log.py - wspólne logowanie błędów do pliku.

Aplikacja ukrywa konsolę (FreeConsole() w main.py) i główne okno Tk działa
w osobnym wątku roboczym (tk_manager.py). W takim układzie zwykłe
`traceback.print_exc()` ląduje w stderr, którego nikt nigdy nie zobaczy -
błąd po prostu znika, a UI zamraża się w połowie zbudowanego stanu (np.
tylko nagłówek + podtytuł, reszta biała), bo Tkinter łapie wyjątki z
callbacków przyciskówswoim domyślnym handlerem i tam je "połyka".

Ten moduł zapisuje pełny traceback do kilku lokalizacji na raz (patrz
`targets` niżej) - przede wszystkim do
C:/Program Files/Jellyfish Parental Controls Logs/app_debug.log, który
CELOWO leży POZA chronionym folderem danych (`paths.DATA_ROOT`), zeby dalo
sie go otworzyc bez uprawnien administratora - zeby dalo sie
zdiagnozowac co sie faktycznie wydarzylo.
"""

import os
import tempfile
import traceback
from datetime import datetime

# Limit rozmiaru KAZDEGO pliku logu - zeby nie rosl w nieskonczonosc (np.
# przy bledzie powtarzajacym sie co kazdy tick Watchdoga = co 5 sekund,
# 24/7, potrafiloby to w kilka dni urosnac do GB). Po przekroczeniu
# odcinamy starsza polowe, zamiast kasowac caly plik - nowy wpis zawsze
# ma jeszcze swiezy kontekst sprzed siebie.
_MAX_LOG_BYTES = 5 * 1024 * 1024  # 5 MB


def _rotate_if_needed(path: str) -> None:
    try:
        if os.path.getsize(path) <= _MAX_LOG_BYTES:
            return
        with open(path, "rb") as f:
            f.seek(-_MAX_LOG_BYTES // 2, os.SEEK_END)
            tail = f.read()
        # Nie tnij w polowie linii/wpisu - odetnij do pierwszego pelnego
        # rekordu (nasze wpisy zaczynaja sie od "\n--- [").
        marker = b"\n--- ["
        cut = tail.find(marker)
        if cut > 0:
            tail = tail[cut:]
        with open(path, "wb") as f:
            f.write(b"--- [log obciety - przekroczyl " +
                     str(_MAX_LOG_BYTES // (1024 * 1024)).encode() +
                     b" MB, starsze wpisy usuniete] ---\n")
            f.write(tail)
    except Exception:
        pass


# Skraca IDENTYCZNE, POD RZAD powtorzenia tego samego wpisu (np. Watchdog
# sprawdzajacy co 5 sekund i za kazdym razem zglaszajacy ten sam problem -
# bez tego 1 realny problem = setki identycznych, pelnych wpisow dziennie).
# Pelny wpis (z tracebackiem) zapisujemy RAZ, przy PIERWSZYM wystapieniu -
# kolejne, dopoki nic sie nie zmieni, dostaja tylko krotki znacznik
# "--||--" (widac, ze problem WCIAZ sie powtarza, bez zaśmiecania pliku).
# CELOWO nie pomijamy ich calkiem - "nic w logu" wygladalo identycznie jak
# "nic sie nie dzieje", wiec nie dalo sie odroznic zawieszonego watchdoga
# od dzialajacego, ktory po prostu milczy. Jesli pozniej pojawi sie inny
# wpis, a potem TEN SAM problem wroci - zostanie zapisany ponownie w
# pelnej formie (to juz nie jest "ten sam wpis pod rzad", tylko nowe
# wystapienie).
_last_signature = None


def _log_targets() -> list[str]:
    # Tylko katalogi aplikacji (i ewentualnie wskazany zmienną środowiskową),
    # nigdy katalog bieżący ani %TEMP% - proces piszący log bywa
    # uprzywilejowany, a te katalogi są zapisywalne przez użytkownika
    # (podstawiony hardlink/symlink pozwalałby obciąć lub dopisać plik).
    targets = []
    env_dir = os.environ.get("JELLYFISHPC_LOG_DIR")
    if env_dir:
        targets.append(os.path.join(env_dir, "app_debug.log"))
    try:
        import paths
        targets.append(os.path.join(paths.LOGS_PUBLIC_DIR, "app_debug.log"))
    except Exception:
        pass
    try:
        import paths
        targets.append(os.path.join(paths.LOGS_DIR, "app_debug.log"))
    except Exception:
        pass
    try:
        targets.append(os.path.join(tempfile.gettempdir(), "JellyfishPC_app_debug.log"))
    except Exception:
        pass
    return targets


def _write(entry: str) -> None:
    wrote_any = False
    for log_path in _log_targets():
        try:
            _rotate_if_needed(log_path)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(entry)
            wrote_any = True
        except Exception:
            continue

    if not wrote_any:
        # Absolutna ostateczność - przynajmniej trafi do konsoli/stderr,
        # jeśli akurat jest widoczna.
        try:
            print(entry)
        except Exception:
            pass


def _timestamp() -> str:
    # Czas lokalny (strefa systemu Windows, na ktorym dziala aplikacja) -
    # bez tego kazdy wpis w logu byl "bezczasowy" i nie dalo sie ustalic,
    # KIEDY dokladnie wystapil dany problem (np. przy diagnozowaniu na
    # podstawie logu przyslanego kilka dni po fakcie).
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(context: str, exc: BaseException | None = None, detail: str = "") -> None:
    signature = (context, str(exc) if exc is not None else None, detail)
    global _last_signature
    if signature == _last_signature:
        # Ten sam wpis co ostatnio, POD RZAD - zamiast pelnego wpisu,
        # krotki znacznik (ale WCIAZ z czasem - inaczej nie dalo by sie
        # sprawdzic, jak dlugo problem trwa/kiedy sie zaczal powtarzac):
        # widac ze problem dalej sie powtarza, bez zaśmiecania pliku
        # dziesiatkami identycznych tracebackow.
        _write(f"--||-- [{_timestamp()}]\n")
        return
    _last_signature = signature

    entry = f"\n--- [{_timestamp()}] [{context}] ---\n"
    if detail:
        entry += detail + "\n"
    if exc is not None:
        entry += "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

    _write(entry)
