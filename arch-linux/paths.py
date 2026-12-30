"""
paths.py - centralny punkt prawdy o tym, GDZIE leżą pliki aplikacji.

Zasada:
- Pliki .py (kod aplikacji) mogą leżeć gdziekolwiek - tam skąd je uruchomiono.
- WSZYSTKIE pozostałe pliki (config/settings.json, config/firebase.json,
  rejestr dzieci, assets/dźwięki, logi) zawsze znajdują się w jednej,
  stałej lokalizacji: C:\\Program Files\\Jellyfish Parental Controls

Dzięki temu nie ma znaczenia, czy main.py uruchamiany jest z Program Files,
z Pulpitu, ze skrótu w Autostarcie, czy z innego folderu - dane zawsze
trafiają w to samo miejsce, więc Panel Rodzica zawsze widzi te same
urządzenia/dzieci niezależnie skąd aplikacja została odpalona.
"""

import os
import shutil
import sys
import tempfile


def _app_dir() -> str:
    """Folder, w którym FAKTYCZNIE leży uruchamiany program:
    - Normalne uruchomienie jako main.py -> folder obok main.py/paths.py
      (dotychczasowe zachowanie, `__file__`).
    - Zbudowane przez PyInstaller (.exe) -> folder OBOK samego pliku .exe.
      WAŻNE: nie może to być sys._MEIPASS (folder tymczasowego wypakowania
      przy --onefile) - assets/ musi PRZETRWAĆ między uruchomieniami, bo
      rodzic ręcznie wrzuca tam własne logo/ikony/dźwięki (patrz
      assets/CZYTAJ_NAZWY_PLIKOW.txt), a _MEIPASS jest kasowany po każdym
      zamknięciu programu. Poza tym `__file__` modułów w spakowanym .exe
      (skompilowanych do archiwum wewnątrz niego) i tak nie wskazuje na
      prawdziwy folder na dysku, więc dla .exe MUSIMY użyć sys.executable."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


# Folder, w którym fizycznie leży kod aplikacji (main.py, paths.py, itd. -
# albo, po spakowaniu, sam plik .exe) - to właśnie obok niego (w podfolderze
# assets/) użytkownik wrzuca własne logo/ikony/dźwięki, zgodnie z
# assets/CZYTAJ_NAZWY_PLIKOW.txt.
APP_DIR = _app_dir()

IS_WINDOWS = sys.platform.startswith("win")

# Windows: stała lokalizacja Program Files (jak dotychczas).
# Linux/Arch: standardowy katalog danych XDG - nic nie ląduje w katalogu
# domowym bezpośrednio ani w miejscach wymagających roota.
if IS_WINDOWS:
    DATA_ROOT = r"C:\Program Files\Jellyfish Parental Controls"
    LOGS_PUBLIC_DIR = r"C:\Program Files\Jellyfish Parental Controls Logs"
else:
    DATA_ROOT = os.environ.get("JELLYFISHPC_DATA_ROOT") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
        "jellyfishpc",
    )
    LOGS_PUBLIC_DIR = os.path.join(DATA_ROOT, "logs")

# Wspólne dane (PIN, role kont, konfiguracja połączenia) NIE mogą leżeć
# w katalogu domowym dziecka - dziecko jest właścicielem HOME i mogłoby
# podmienić PIN albo nadać sobie rolę rodzica. Instalator tworzy ten
# katalog jako root (0700) i uruchamia linux_broker.py, który jako jedyny
# czyta/zapisuje te pliki. W trybie deweloperskim/testowym (brak katalogu
# i brak zmiennej) zostajemy przy DATA_ROOT, żeby nie wymagać roota.
if IS_WINDOWS:
    SHARED_ROOT = DATA_ROOT
    USES_SHARED_CONFIG = False
else:
    # Katalog utworzony przez instalator jest nadrzędny wobec zmiennych
    # środowiskowych - dziecko nie może wskazać własnego „shared root”
    # w HOME, żeby podmienić role/PIN. Zmienna ma znaczenie tylko wtedy,
    # gdy /var/lib/jellyfishpc jeszcze nie istnieje (dev/testy).
    _SYSTEM_SHARED_ROOT = "/var/lib/jellyfishpc"
    if os.path.isdir(_SYSTEM_SHARED_ROOT):
        SHARED_ROOT = _SYSTEM_SHARED_ROOT
        USES_SHARED_CONFIG = True
    else:
        SHARED_ROOT = os.environ.get("JELLYFISHPC_SHARED_ROOT") or _SYSTEM_SHARED_ROOT
        USES_SHARED_CONFIG = (bool(os.environ.get("JELLYFISHPC_SHARED_ROOT"))
                              or os.path.isdir(SHARED_ROOT))
    if not USES_SHARED_CONFIG:
        SHARED_ROOT = DATA_ROOT
try:
    os.makedirs(LOGS_PUBLIC_DIR, exist_ok=True)
except Exception:
    pass


def _can_write(directory: str) -> bool:
    try:
        os.makedirs(directory, exist_ok=True)
        probe = os.path.join(directory, ".write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _resolve_root() -> str:
    # watchdog_app.py, uruchamiajac JellyfishPC, PRZEKAZUJE juz gotowa,
    # rozwiazana sciezke przez zmienna srodowiskowa (proces dziala wtedy z
    # tokenem SYSTEM, wiec i tak ma pelny dostep - nie ma tu czego
    # zgadywac/testowac). Ufamy jej bezposrednio - to jedyny w pelni
    # niezawodny sposob, patrz uzasadnienie w watchdog_app.py.
    override = os.environ.get("JELLYFISHPC_DATA_ROOT")
    if override:
        return override

    # Linux/Arch: dane zawsze w katalogu XDG (albo JELLYFISHPC_DATA_ROOT),
    # bez zgadywania i bez fallbacków do Program Files.
    if not IS_WINDOWS:
        try:
            os.makedirs(DATA_ROOT, exist_ok=True)
            os.chmod(DATA_ROOT, 0o700)
        except Exception:
            pass
        return DATA_ROOT

    # Bez Watchdoga (uruchomienie reczne/deweloperskie, start.bat, itd.):
    # DATA_ROOT juz istnieje (normalna sytuacja PO instalacji/ochronie
    # folderu) -> uzywamy go, NIEZALEZNIE od tego, czy TO KONKRETNE konto
    # ma prawo zapisu bezposrednio w samym katalogu glownym - po
    # folder_protect.protect_tree() zadne zwykle konto (w tym administrator
    # bez tokenu SYSTEM) nie ma tam JUZ ZADNEGO dostepu, i tak ma byc
    # (patrz folder_protect.py) - to nie jest awaria wymagajaca fallbacku,
    # to jest cel tej ochrony. Jedyny realny sygnal "ten katalog naprawde
    # nie jest jeszcze uzywalny" to jego BRAK (swiezy dev-setup przed
    # pierwszym uruchomieniem watchdoga/instalatora).
    if os.path.isdir(DATA_ROOT):
        return DATA_ROOT

    if _can_write(DATA_ROOT):
        return DATA_ROOT

    # Fallback nr 1 - folder obok kodu aplikacji (używany, gdy stała ścieżka
    # jest niedostępna, np. brak uprawnień administratora).
    try:
        fallback = os.path.join(APP_DIR, "_jellyfish_data")
        if _can_write(fallback):
            return fallback
    except Exception:
        pass

    # Fallback nr 2 (KRYTYCZNE, patrz niżej) - katalog danych aplikacji w
    # profilu bieżącego użytkownika. Potrzebny np. gdy cała aplikacja
    # (razem z .py) leży w Program Files bez uprawnień administratora - w
    # takim wypadku fallback nr 1 również nie jest zapisywalny.
    try:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
        fallback2 = os.path.join(base, "JellyfishPC", "_jellyfish_data")
        if _can_write(fallback2):
            return fallback2
    except Exception:
        pass

    # Ostateczność - katalog tymczasowy systemu. Prawie zawsze zapisywalny
    # niezależnie od uprawnień, więc importu tego modułu NIGDY nie powinien
    # przerwać nieobsłużony wyjątek (a to właśnie przerywało cichy start
    # całej aplikacji: gdy `import paths` rzucał wyjątek na etapie
    # importów w main.py, żaden fragment kodu nie miał jeszcze szansy tego
    # zalogować przez debug_log, więc program „nie startował” bez śladu w
    # logach).
    fallback3 = os.path.join(tempfile.gettempdir(), "JellyfishPC_data")
    os.makedirs(fallback3, exist_ok=True)
    return fallback3


ROOT = _resolve_root()

CONFIG_DIR = os.path.join(ROOT, "config")
LOGS_DIR = os.path.join(ROOT, "logs")
DATA_DIR = os.path.join(ROOT, "data")

# WAŻNE: assets/ (logo, ikony, dźwięki) to pliki, które użytkownik wrzuca
# RĘCZNIE do folderu obok main.py - dlatego, w odróżnieniu od CONFIG_DIR/
# LOGS_DIR/DATA_DIR, NIE idą za ROOT (który może wylądować w Program Files,
# w profilu użytkownika albo w katalogu tymczasowym, w zależności od
# uprawnień). Gdyby ASSETS_DIR zależał od ROOT, to pliki wrzucone do
# assets/ w folderze z kodem apki w wielu wypadkach nigdy nie zostałyby
# znalezione - dokładnie to powodowało, że podmienione logo/ikony nie
# działały. ASSETS_DIR wskazuje więc zawsze na folder assets/ leżący obok
# kodu aplikacji.
ASSETS_DIR = os.path.join(APP_DIR, "assets")
ICONS_DIR = os.path.join(ASSETS_DIR, "icons")

for _d in (CONFIG_DIR, ASSETS_DIR, ICONS_DIR, LOGS_DIR, DATA_DIR):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass

# PyInstaller >= 6 (onedir) wrzuca --add-data do <folder exe>\\_internal\\ (to jest
# sys._MEIPASS), a NIE obok .exe. Kod wyzej szuka assets/ obok .exe (zeby
# rodzic mogl tam podrzucac wlasne pliki), wiec bez tego kroku czcionki
# ikon, logo i dzwieki "nie istnieja". Przy starcie dokopiowujemy brakujace
# pliki z paczki do ASSETS_DIR (istniejacych - w tym wlasnych - nie ruszamy).
def _seed_bundled_assets():
    if not getattr(sys, "frozen", False):
        return
    bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "assets")
    if not os.path.isdir(bundled):
        return
    if os.path.normcase(os.path.abspath(bundled)) == os.path.normcase(os.path.abspath(ASSETS_DIR)):
        return

    def _copy_if_missing(src, dst):
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
        return dst

    try:
        shutil.copytree(bundled, ASSETS_DIR, dirs_exist_ok=True, copy_function=_copy_if_missing)
    except Exception:
        pass


_seed_bundled_assets()

# Diagnostyka przy KAŻDYM starcie: zapisujemy do logu, SKĄD faktycznie
# czytane/zapisywane są dane w tym uruchomieniu. To najczęstsza przyczyna
# zgłoszeń "ustawienia resetują się za każdym razem" - aplikacja pisze
# poprawnie do jakiegoś folderu, ale to NIE JEST ten sam folder co
# poprzednio (bo np. DATA_ROOT jest akurat niedostępny dla tego konta i
# program po cichu ląduje w innym, zapasowym miejscu, gdzie nic z
# poprzedniego uruchomienia nie ma). Bez tego wpisu w logu nie dało się
# tego odróżnić od "zapis się faktycznie nie udał".
try:
    import debug_log as _debug_log

    if os.environ.get("JELLYFISHPC_DATA_ROOT"):
        _root_reason = "wymuszone przez zmienną środowiskową JELLYFISHPC_DATA_ROOT (Watchdog)"
    elif ROOT == DATA_ROOT:
        _root_reason = ("stała lokalizacja docelowa (Program Files) - normalna sytuacja po instalacji"
                        if IS_WINDOWS else
                        "katalog danych XDG (~/.local/share/jellyfishpc) - wersja Linux")
    elif ROOT == os.path.join(APP_DIR, "_jellyfish_data"):
        _root_reason = (
            "FALLBACK obok pliku .exe/.py - DATA_ROOT (Program Files) był niedostępny "
            "(brak uprawnień administratora / folder zablokowany dla tego konta)"
        )
    elif ROOT == os.path.join(tempfile.gettempdir(), "JellyfishPC_data"):
        _root_reason = (
            "FALLBACK w folderze TYMCZASOWYM systemu - ostateczność, żaden inny folder nie był "
            "zapisywalny. UWAGA: dane tu zapisane mogą zniknąć (Windows/antywirus czyszczą Temp), "
            "to bardzo prawdopodobna przyczyna resetowania się ustawień."
        )
    else:
        _root_reason = "FALLBACK w profilu użytkownika Windows (LOCALAPPDATA/APPDATA)"

    _debug_log.log(
        "paths:root_resolved",
        detail=(
            f"ROOT={ROOT!r} ({_root_reason}); APP_DIR={APP_DIR!r}; "
            f"frozen(.exe)={getattr(sys, 'frozen', False)}; DATA_ROOT_dostepny={os.path.isdir(DATA_ROOT)}"
        ),
    )
except Exception:
    pass

# Ustawienia profilu aktywnego na TYM uruchomieniu (rodzic lub konkretne dziecko)
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

# Ustawienia WSPÓLNE dla całego komputera (PIN rodzica, język, flaga czy
# kreator konfiguracji był już uruchamiany) - niezależne od tego, które
# konto Windows w danej chwili odpaliło aplikację.
if USES_SHARED_CONFIG:
    GLOBAL_SETTINGS_FILE = os.path.join(SHARED_ROOT, "config", "global_settings.json")
else:
    GLOBAL_SETTINGS_FILE = os.path.join(CONFIG_DIR, "global_settings.json")

# Osobny plik statystyk/limitu czasu DLA KAŻDEGO konta Windows z osobna
# (kluczowane po SID) - dzięki temu kilkoro dzieci może mieć własne,
# niezależne od siebie konta na tym samym komputerze.
PROFILES_DIR = os.path.join(DATA_DIR, "profiles")
# Nie może to wywalić importu całej aplikacji, gdy katalog już istnieje,
# ale biezace konto nie ma prawa go odczytać (Windows potrafi wtedy zwrocic
# FileExistsError mimo exist_ok=True, bo isdir() jest fałszywe z powodu ACL).
try:
    os.makedirs(PROFILES_DIR, exist_ok=True)
except OSError:
    pass

# Mapa: SID konta Windows -> rola (rodzic/dziecko) + nazwa urządzenia
# w Appwrite + nazwa wyświetlana. Wypełniana przez kreator konfiguracji
# (onboarding.py), odczytywana przy każdym starcie aplikacji.
if USES_SHARED_CONFIG:
    ACCOUNTS_FILE = os.path.join(SHARED_ROOT, "config", "accounts.json")
else:
    ACCOUNTS_FILE = os.path.join(CONFIG_DIR, "accounts.json")

# Wspólne dane połączenia z Appwrite (adres bazy, token) + tożsamość
# tego urządzenia/konta (device_id, rola).
FIREBASE_FILE = os.path.join(CONFIG_DIR, "firebase.json")


def profile_file_for_sid(sid: str) -> str:
    """Ścieżka do pliku ze statystykami/limitem czasu konkretnego konta Windows."""
    safe = "".join(c for c in (sid or "unknown") if c.isalnum() or c in "-_")
    return os.path.join(PROFILES_DIR, f"{safe}.json")
