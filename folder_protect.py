"""
folder_protect.py - blokada folderu danych, ustawiana NATYWNIE w Pythonie
(pywin32/win32security), bez wywoływania icacls.exe ani osobnego skryptu
PowerShell (2_protect_and_schedule.ps1 zostaje w repo jako
STARA, opcjonalna metoda - ta tutaj jest teraz właściwą, używaną przez
watchdog_app.py).

SCHEMAT UPRAWNIEŃ (na wyraźne życzenie - wersja "twarda")
-----------------------------------------------------------
Na całym drzewie paths.DATA_ROOT (nie tylko config\\, jak w starszej
wersji tego projektu):

    ALLOW SYSTEM                (S-1-5-18)     - Pełna kontrola
    ALLOW BUILTIN\\Administrators (S-1-5-32-544) - Pełna kontrola

Żadnego jawnego Deny. DACL jest "protected" (PROTECTED_DACL_SECURITY_
INFORMATION zrywa dziedziczenie z folderu nadrzędnego, np. luźniejszych
uprawnień z "C:\\Program Files") i zawiera WYŁĄCZNIE te dwa wpisy Allow -
KAŻDE inne konto (w tym każde dziecko i rodzic-nie-administrator) dostaje
odmowę dostępu DOMYŚLNIE, bo żaden ACE go nie dotyczy - w Windows brak
pasującego ACE = brak dostępu, nie trzeba tego jawnie wymuszać osobnym
Deny.

UWAGA (BŁĄD, KTÓRY TU BYŁ - dlaczego jawnego Deny(BUILTIN\\Users) już
CELOWO nie ma)
-------------------------------------------------------------------------
Wcześniejsza wersja tej funkcji dodawała explicit Deny dla
BUILTIN\\Users (S-1-5-32-545) PRZED wpisami Allow. W kanonicznej
kolejności ACE (Deny zawsze przed Allow) Windows sprawdza Deny
NAJPIERW i, jeśli trafi na DOWOLNY SID z Twojego tokenu (nie tylko
główny SID konta, ale KAŻDĄ grupę, do której należysz), odmawia
dostępu - zanim w ogóle dojdzie do dalszego Allow dla innego SID w tym
samym tokenie. Problem: konto SYSTEM (S-1-5-18) DOMYŚLNIE jest też
członkiem grupy BUILTIN\\Users - więc explicit Deny(BUILTIN\\Users)
odcinał RÓWNIEŻ SYSTEM, mimo dalszego Allow(SYSTEM) w tym samym DACL.
Efekt: watchdog_app.py dostawał "Odmowa dostępu" z CreateProcessAsUser
przy próbie uruchomienia JellyfishPC.exe leżącego w tym drzewie - a
sama ta funkcja zgłaszała sukces ("X obiektów zabezpieczonych, 0
błędów"), bo SAM ZAPIS ACL się udawał; błąd ujawniał się dopiero przy
PÓŹNIEJSZYM odczycie/wykonaniu pliku przez token, który przez
przynależność do BUILTIN\\Users łapał się na ten Deny. Komentarz niżej
("celowo NIE używamy Everyone/Authenticated Users") był słuszny w
duchu, ale niekompletny - BUILTIN\\Users ma dokładnie tę samą wadę, i
dlatego usunięto jawny Deny w ogóle (patrz DACL wyżej).

KONSEKWENCJA (patrz watchdog_app.py)
--------------------------------------
Skoro ŻADNE zwykłe konto (w tym rodzica-nie-admina i dziecka) nie ma
już bezpośrednio ŻADNEGO dostępu do tego folderu - nie może go nawet
"przejść" (traverse) - to JellyfishPC uruchomiony pod zwykłym,
niezmienionym tokenem takiego konta w ogóle nie mógłby odczytać
main.py/JellyfishPC.exe, żeby się uruchomić. Dlatego watchdog_app.py
uruchamia JellyfishPC tokenem SYSTEM "przesuniętym" do sesji danego
konta (patrz komentarz bezpieczeństwa na górze watchdog_app.py) -
to jest NIEZBĘDNE dopełnienie tej blokady, nie osobna, niezależna
funkcja.

Ta funkcja jest w pełni idempotentna/samo-naprawcza - watchdog_app.py
wywołuje ją przy KAŻDYM starcie, więc nie trzeba jej uruchamiać ręcznie
po instalacji (choć nadal można, patrz setup_watchdog.bat,
dla natychmiastowego efektu bez czekania na restart).
"""

import os
import traceback

import win32security
import ntsecuritycon as ntc

try:
    import debug_log
except Exception:
    debug_log = None


def _log(msg: str, error: bool = True):
    line = f"[folder_protect] {msg}"
    if not error:
        try:
            print(line)
        except Exception:
            pass
        return
    if debug_log:
        try:
            debug_log.log(line)
            return
        except Exception:
            pass
    try:
        print(line)
    except Exception:
        pass


# Dobrze znane SID-y (niezależne od języka Windows - S-1-5-32-544/
# S-1-5-18 są zawsze te same, patrz uzasadnienie tego podejścia już w
# istniejącym 2_protect_and_schedule.ps1). UWAGA: CELOWO
# nie ma tu już SID-u BUILTIN\\Users (S-1-5-32-545) - patrz duże
# wyjaśnienie w docstringu modułu ("BŁĄD, KTÓRY TU BYŁ") - SYSTEM jest
# domyślnie członkiem BUILTIN\\Users, więc jawny Deny na ten SID
# odcinał również SYSTEM.
_SID_ADMINS = win32security.ConvertStringSidToSid("S-1-5-32-544")
_SID_SYSTEM = win32security.ConvertStringSidToSid("S-1-5-18")

# Flagi dziedziczenia ACE (winnt.h) - obiekt (plik) I kontener (folder)
# dziedziczy tę samą regułę w dół całego drzewa.
_OBJECT_INHERIT_ACE = 0x1
_CONTAINER_INHERIT_ACE = 0x2
_INHERIT_ALL = _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE


def _build_dacl() -> win32security.ACL:
    # BEZ jawnego Deny - patrz duże wyjaśnienie w docstringu modułu.
    # DACL zawierający WYŁĄCZNIE te dwa Allow, w połączeniu z
    # PROTECTED_DACL_SECURITY_INFORMATION w _apply_to_one (zrywa
    # dziedziczenie), sam w sobie blokuje każde inne konto - brak
    # pasującego ACE = brak dostępu, bez ryzyka złapania SYSTEM na
    # Deny przez wspólną grupę (BUILTIN\\Users).
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAceEx(
        win32security.ACL_REVISION, _INHERIT_ALL,
        ntc.FILE_ALL_ACCESS, _SID_SYSTEM)
    dacl.AddAccessAllowedAceEx(
        win32security.ACL_REVISION, _INHERIT_ALL,
        ntc.FILE_ALL_ACCESS, _SID_ADMINS)
    return dacl


def _apply_to_one(path: str, dacl: win32security.ACL) -> bool:
    try:
        # PROTECTED_DACL_SECURITY_INFORMATION = zrywa dziedziczenie z
        # folderu nadrzędnego (odpowiednik "icacls /inheritance:r") -
        # bez tego stara, luźniejsza reguła odziedziczona mogłaby nadal
        # obowiązywać obok naszej nowej.
        win32security.SetNamedSecurityInfo(
            path,
            win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION
            | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, dacl, None,
        )
        return True
    except Exception as e:
        _log(f"nie udalo sie ustawic ACL na {path!r}: {e}")
        return False


def protect_tree(root: str) -> None:
    """Ustawia Deny(Users)/Allow(SYSTEM,Administratorzy) na `root` ORAZ
    na każdym istniejącym już pliku/podfolderze w środku (nowe ACE na
    samym `root` mają flagi dziedziczenia, więc obejmą automatycznie
    WSZYSTKO co powstanie w przyszłości - ale to, co już istnieje, trzeba
    dotknąć jawnie, stąd przejście po drzewie)."""
    if not os.path.isdir(root):
        _log(f"{root!r} jeszcze nie istnieje - pomijam (zostanie ochroniony przy nastepnym starcie).", error=False)
        return

    dacl = _build_dacl()
    ok = _apply_to_one(root, dacl)

    count = 0
    errors = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames:
            if _apply_to_one(os.path.join(dirpath, name), dacl):
                count += 1
            else:
                errors += 1
        for name in filenames:
            if _apply_to_one(os.path.join(dirpath, name), dacl):
                count += 1
            else:
                errors += 1

    _log(f"ochrona {root!r}: root_ok={ok}, {count} obiektow zabezpieczonych, {errors} bledow.",
         error=(errors > 0 or not ok))


if __name__ == "__main__":
    # Pozwala uruchomić ręcznie: `python folder_protect.py` (musi być
    # Administrator/SYSTEM) - dla natychmiastowego efektu bez czekania
    # na najbliższy start watchdog_app.py, np. z
    # setup_watchdog.bat.
    import sys
    import paths
    target = sys.argv[1] if len(sys.argv) > 1 else paths.DATA_ROOT
    try:
        protect_tree(target)
        print(f"OK - {target} zabezpieczony.")
    except Exception:
        print("BLAD:")
        traceback.print_exc()
        sys.exit(1)
