"""
version.py - pojedyncze, scentralizowane źródło numeru wersji JellyfishPC.

PO CO TO JEST: wersja jest porównywana z tagiem najnowszego wydania
GitHub przez updater.py. Instalator zapisuje tę samą wartość w rejestrze
Windows podczas instalacji lub aktualizacji. To zadanie na później.

WAŻNE PRZY WYDANIU NOWEJ WERSJI: utwórz opublikowany tag GitHub w formacie
vMAJOR.MINOR.PATCH i dołącz podpisany plik JellyfishSetup-Windowsx64.exe. Repozytorium
musi być publiczne - updater celowo nie zawiera prywatnego tokenu GitHub.
Wartość APP_VERSION musi odpowiadać tagowi wydania.
"""

APP_VERSION = "1.2.7"
