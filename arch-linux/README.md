# 🕹️ Jellyfish Parental Controls - Open Source dla Windows 11

Lepsza alternatywa dla Microsoft Family Safety. Nie blokuje gry w połowie ruchu!

---

## ✅ Co robi aplikacja

| Funkcja | Opis |
|---|---|
| 👨‍👩‍👧 **Konta rodzica i dziecka** | Przy pierwszym uruchomieniu wybierasz typ konta - dziecko ma pełną blokadę, rodzic widzi to samo, ale bez blokady |
| ⏱️ **Limit czasu wg dnia tygodnia** | Osobny limit dla każdego dnia tygodnia (np. mniej w tygodniu, więcej w weekend) - liczy czas spędzony na komputerze i blokuje po przekroczeniu limitu przypisanego do danego dnia (konto dziecka) |
| 🔔 **Popup 15 minut** | Mały zaokrąglony toast na dole ekranu |
| 🔔 **Popup 2 minuty** | Czerwony alert z dźwiękiem |
| 🎮 **Wykrywanie gier** | 30s przed blokadą wysyła Escape do ETS2 / CS2 / Minecraft itp. |
| 🔒 **Blokada ekranu** | Windows LockWorkStation - nie kill-process |
| 🔐 **PIN rodzica** | Dodawanie czasu bez hasła Windows |
| 🖥️ **Tray icon** | Ikona z kółkiem postępu pozostałego czasu (na koncie rodzica - bez licznika i bez podpowiedzi z czasem) |
| 🧒 **Panel Rodzica → Dzieci** | Podgląd i zdalne zarządzanie WSZYSTKIMI dziećmi - tymi skonfigurowanymi na tym komputerze i tymi widocznymi w Appwrite |

---

## 🚀 Instalacja

### Wymagania
- Windows 11 (działa też na 10)
- Do budowania ze źródeł: Python 3.11 lub nowszy → https://python.org

### Kroki

1. **Zainstaluj aplikację** do `C:\Program Files\Jellyfish Parental Controls` przy użyciu `JellyfishSetup-Windowsx64.exe`. Instalator zabezpiecza pliki przed zapisem przez zwykłe konta Windows.

2. **(Opcjonalne) Dodaj dźwięki** - wrzuć do folderu `assets\` w katalogu instalacji (wymaga uprawnień administratora):
   - `dzwonek.mp3` - odtwarzany przy końcu czasu
   - `warn.mp3` - ostrzeżenie (15 min i 2 min)
   - Bez plików: użyte zostaną dźwięki systemowe Windows

3. Przy pierwszym uruchomieniu zobaczysz **kreator konfiguracji**:
   - wybór języka,
   - (opcjonalnie) połączenie z Appwrite - jeden przycisk „Połącz z
     Appwrite”, patrz sekcja „Połączenie z Appwrite” niżej. Wymaga
     zaakceptowania regulaminu, polityki prywatności oraz zgody na zmiany
     wprowadzane na Twoim koncie Appwrite (linki widoczne w kreatorze;
     po kliknięciu „Połącz z Appwrite” zaznaczonych zgód nie da się już
     odznaczyć),
   - **lista wszystkich kont Windows wykrytych na tym komputerze** (po SID) -
     dla każdego oznaczasz, czy to Rodzic, Dziecko, czy Pominięty. Konto
     dziecka **nie może mieć uprawnień administratora** - jeśli ma, kreator
     pokaże ostrzeżenie i przycisk usuwający te uprawnienia. Dla każdego
     dziecka podajesz też unikalną nazwę urządzenia (zablokowaną, jeśli
     taka nazwa istnieje już na tym komputerze albo w Appwrite),
   - ustawienie wspólnego PINu rodzica.

   Jeśli później dodasz nowe konto Windows (np. dla kolejnego dziecka), przy
   jego pierwszym uruchomieniu aplikacji pojawi się krótkie okienko z
   pytaniem tylko o rolę TEGO konta - bez powtarzania całego kreatora.

4. **(Opcjonalne) Napraw lub skonfiguruj autostart**:
   ```
   autostart_setup.bat
   ```
   Zadanie systemowe uruchamia wyłącznie watchdog z chronionego katalogu Program Files; skrypt odmówi rejestracji, jeśli instalacja nie istnieje albo nie da się zabezpieczyć jej plików.

Do budowania ze źródeł uruchom `build_all.bat`, a następnie zainstaluj utworzony `dist\JellyfishSetup-Windowsx64.exe`. Nie rejestruj zadania SYSTEM wskazującego na wypakowany katalog źródłowy, Pulpit ani OneDrive.

---

## 📂 Gdzie trzymane są dane

Pliki uruchamiane przez zadanie SYSTEM muszą znajdować się w chronionym
katalogu instalacyjnym Program Files. Nie konfiguruj autostartu do kodu w
folderze użytkownika, Pulpicie ani OneDrive. **Wszystkie pozostałe pliki** -
ustawienia, konfiguracja Appwrite, mapa kont Windows,
statystyki poszczególnych dzieci, dźwięki i logi - zawsze trafiają do
jednej, stałej lokalizacji:

```
C:\Program Files\Jellyfish Parental Controls\
├── config\
│   ├── global_settings.json  # PIN rodzica, język, flaga ukończenia kreatora (wspólne dla całego PC)
│   ├── accounts.json         # mapa: SID konta Windows -> rola/device_id/nazwa
│   └── firebase.json         # adres bazy Appwrite, ID projektu, sesja logowania (nazwa pliku historyczna, patrz niżej)
├── assets\                    # dzwonek.mp3, warn.mp3, logo.png, icon.ico
├── data\
│   └── profiles\              # jeden plik statystyk/limitu czasu NA KAŻDE konto (per SID)
└── logs\
```

Jeśli z jakiegoś powodu aplikacja nie ma uprawnień do zapisu w Program Files
(np. praca deweloperska bez admina), automatycznie użyje folderu zapasowego
obok plików `.py` - ale w normalnej instalacji na Windows zawsze użyje
powyższej stałej ścieżki.

---

## 👨‍👩‍👧 Konto rodzica vs konto dziecka (na podstawie SID Windows)

Aplikacja rozpoznaje, na którym koncie Windows aktualnie działa, po jego
**SID** (`whoami /user`) - dzięki temu kilkoro dzieci może mieć osobne
konta Windows na tym samym komputerze, każde z własnym, niezależnym
limitem czasu, a rodzic przypisuje role wszystkim kontom naraz w jednym
kreatorze.

- **Konto dziecka** - zachowanie takie jak dotychczas: licznik czasu, ostrzeżenia,
  blokada ekranu po przekroczeniu limitu. **Nie może mieć uprawnień
  administratora Windows** - kreator to wymusza (dziecko z prawami admina
  mogłoby samodzielnie wyłączyć kontrolę rodzicielską).
- **Konto rodzica** - dokładnie ten sam interfejs i statystyki co u dziecka,
  ale komputer **nigdy nie zostaje zablokowany**. W zasobniku systemowym
  widoczna jest tylko jedna opcja: **Panel Rodzica** (podpowiedź przy ikonie
  pokazuje samą nazwę aplikacji, bez pozostałego czasu). Wewnątrz panelu, w
  sekcji **Dzieci**, znajdziesz listę wszystkich dzieci - skonfigurowanych
  lokalnie na tym komputerze (po SID) oraz tych zarejestrowanych w Appwrite
  (mogą być na innych komputerach) - z możliwością zdalnego dodania/odjęcia
  czasu, zmiany limitu dziennego i zablokowania urządzenia.

---

## ⚙️ Konfiguracja

Po uruchomieniu kliknij prawym na ikonę zegarka w zasobniku → **Panel Rodzica**.

Przy pierwszym uruchomieniu **nie ma PINu** - ustaw go od razu w kreatorze konfiguracji.

### Domyślne ustawienia (edytuj w `C:\Program Files\Jellyfish Parental Controls\config\settings.json`):
```json
{
  "daily_limit_minutes": 120,
  "weekly_limits": {
    "monday": 120, "tuesday": 120, "wednesday": 120, "thursday": 120,
    "friday": 120, "saturday": 120, "sunday": 120
  },
  "role": "child",
  "game_processes": ["eurotrucks2.exe", "cs2.exe", "minecraft.exe", ...]
}
```

`daily_limit_minutes` to zawsze limit **dzisiejszego** dnia - przeliczany
automatycznie każdej nocy na podstawie `weekly_limits`. `weekly_limits` jest
źródłem prawdy: to w nim trzymany jest osobny limit dla każdego dnia tygodnia.

### 📅 Limity dzienne per dzień tygodnia

Klikając **„Zmień limit"** w Panelu Rodzica (zarówno dla tego komputera, jak
i zdalnie dla dowolnego dziecka w sekcji **Dzieci**) zobaczysz 7 pól - po
jednym na każdy dzień tygodnia. Zmiana zapisuje się od razu:
- **lokalnie** - w pliku profilu dziecka (`data\profiles\<SID>.json`),
- **zdalnie** - jeśli baza Appwrite jest podłączona, zmiana od razu trafia
  też do bazy (a jeśli zmieniasz limit zdalnie dziecku, komenda dotrze do
  jego komputera przy najbliższym sprawdzeniu komend - maksymalnie kilka
  sekund).

Jeśli baza Appwrite zostanie podłączona **już po** uruchomieniu aplikacji
(np. dopiero teraz połączysz ją kreatorem w Panelu Rodzica → Appwrite), aplikacja
wykryje to automatycznie w ciągu ok. 1 sekundy i sama zacznie wysyłać stan
oraz odbierać komendy.

---

## 🐘 Połączenie z Appwrite

Kreator (`appwrite_wizard.py`) uruchamia się przy pierwszej konfiguracji oraz
później z **Panelu Rodzica → Appwrite → „Zmień połączenie z Appwrite”**.
Jeden przycisk - **„Połącz z Appwrite”**:

1. Otwiera przeglądarkę i loguje Cię do Appwrite Cloud (OAuth2 + PKCE, klient
   publiczny, adres powrotu `http://127.0.0.1:53682/callback`).
2. Używa projektu „Jellyfish Parental Controls Database” z Twojego konta albo
   tworzy nowy (jeśli to się nie uda - używa projektu wybranego na ekranie zgody).
3. Zakłada bazę `jellyfish_pc` z 5 tabelami (TablesDB), wiersze startowe oraz
   jednego użytkownika projektu do logowania API - wszystko lokalnie, tokenem OAuth.
4. Konto użytkownika projektu zakłada **broker** (proces SYSTEM): dostaje od
   aplikacji tymczasowy token OAuth, generuje losowe hasło, loguje się i zapisuje
   w `config\firebase.json` (nazwa pliku historyczna) blob zaszyfrowany Windows
   DPAPI (`secret_store.py`) z **sesją**. Odszyfruje go tylko SYSTEM. Aplikacja
   dostaje wyłącznie uchwyt, który zatwierdza zapis. **Domyślnie hasło nie jest
   nigdzie zapamiętywane** - po zalogowaniu broker o nim zapomina.
5. **Odnawianie sesji - dwa tryby do wyboru w kreatorze:**
   * *domyślnie, ręcznie*: sesja trwa do wygaśnięcia (domyślnie rok), 30 dni
     przed końcem konto rodzica dostaje powiadomienie, a odnowienie to jedno
     kliknięcie („Zmień połączenie”);
   * *opcjonalnie, automatycznie* (checkbox „Odnawiaj połączenie automatycznie”):
     broker zapamiętuje zaszyfrowane dane logowania i sam odnawia sesję 30 dni
     przed końcem, po wygaśnięciu i po unieważnieniu (z przerwami po porażkach,
     bez fałszywych alarmów przy braku internetu). Gdy się nie uda, powiadomienie
     jak wyżej.
   Appwrite nie ma dla zwykłych sesji e-mailowych pary „długi + krótki token” z
   refresh tokenem (`updateSession` służy tylko do odświeżania tokenów dostawców
   OAuth), dlatego bezobsługowe odnawianie wymaga zapamiętanego hasła.
   Token OAuth kreatora żyje tylko w pamięci i krótko.

**Procesy aplikacji nie widzą sekretów.** Zapytania do bazy wykonuje broker,
który sprawdza uprawnienia wołającego (`broker_core.py`): dziecko może czytać
i aktualizować tylko własny wiersz stanu oraz zerować własne wykonane
komendy - nie wyda komendy, nie zdejmie zdalnej blokady, nie przeczyta cudzych
danych. Broker odmawia też dziecku odczytu hasha PIN-u i zapisu PIN-u/ról
(wymagany administrator albo PIN); PIN jest hashowany scrypt-em z solą, ze starego
SHA-256 broker przechodzi po pierwszym poprawnym wpisaniu, a odmowy dostępu
zapisuje w swoim logu. Zdarzenia Realtime trzyma broker, a
aplikacja pyta go długim odpytywaniem. Dostęp do danych kontrolują też uprawnienia tabel (`users` - tylko zalogowani
użytkownicy projektu; patrz `appwrite_schema.py`). Zmiany w bazie trafiają do
aplikacji natychmiast przez Appwrite Realtime (WebSocket).

Wszystkie linki w aplikacji (regulamin, polityka prywatności, logowanie do
Appwrite) otwierają się w domyślnej przeglądarce zalogowanego użytkownika -
bez okna „Wybierz aplikację” (patrz `browser_open.py`).

**Wygoda i mały transfer (domyślne ustawienia):** broker odnawia sesję sam i nie
alarmuje przy chwilowym braku internetu (tylko odrzucone hasło daje komunikat);
raz na dobę wysyła malutki sygnał życia, jeśli projekt jest bezczynny (darmowe
projekty Appwrite są wstrzymywane po tygodniu bez aktywności); PIN rodzica
działa w panelu bez ponawiania przez 10 minut od ostatniego użycia (maks. 2 h)
i nie jest dołączany do zwykłej synchronizacji; stan dziecka idzie co 2 minuty
podczas gry, tylko zmienione pola, odpowiedzi są kompresowane (gzip), połączenie
HTTPS jest trwałe, a ping WebSocketa sam wydłuża się z 20 do maks. 50 s, jeśli
połączenie jest stabilne. Ciekawostki są pobierane po zdarzeniu (zabezpieczenie
co 6 h), a zapasowa kontrola komend co 15 min.

Jest też opcja ręczna (dla własnego projektu z już przygotowaną bazą): adres
API, Project ID oraz e-mail/hasło użytkownika projektu.

Zmiana połączenia w Panelu Rodzica **kopiuje** dane (dzieci, ciekawostki) do
nowej bazy; starej bazy nie kasuje (patrz `appwrite_client.migrate`).

**Format danych:** Appwrite nie ma kolumn JSON, więc `weekly_limits`, `commands`
i `facts` są zapisane jako tekst JSON. Wiersze `children`/`time_requests` mają
`$id` wyliczone z nazwy urządzenia (`appwrite_schema.row_id_for_device`), a
nazwa jest też w polu `device_id`.

---

## 🎮 Obsługiwane gry (auto-Escape)

- Euro Truck Simulator 2
- American Truck Simulator  
- Counter-Strike 2 / CS:GO
- Minecraft (Java i Bedrock)
- Fortnite
- Roblox
- GTA V

Dodaj własne w **Panel Rodzica → Ustawienia** lub w `config/settings.json`.

---

## 🔌 „Połącz z Appwrite” bez własnego serwera (PKCE)

Całe logowanie i konfiguracja dzieją się **lokalnie**: PKCE + tymczasowy
odbiornik na `127.0.0.1`, bez żadnego backendu i bez `client_secret`.
`client_id` aplikacji (`6ac9f2d5002816863b92`) nie jest tajny; można go
nadpisać zmienną `JELLYFISHPC_OAUTH_CLIENT_ID` lub plikiem `oauth_client_id.txt`.
Instrukcja testów (atrapa Appwrite i prawdziwe konto): `local_test/CZYTAJ.txt`.

## 🛡️ Ochrona folderu danych i autostart (JellyfishWatchdog)

Folder danych (`C:\Program Files\Jellyfish Parental Controls\`) jest w
całości zablokowany dla każdego zwykłego konta na komputerze (Deny -
zero dostępu, nawet do sprawdzenia że folder istnieje) i dostępny
wyłącznie dla SYSTEM oraz Administratorów - ustawiane natywnie w
Pythonie przez `folder_protect.py` (bez icacls/PowerShell).

Ponieważ w efekcie żadne zwykłe konto nie może już samo odczytać nawet
plików samej aplikacji, autostart obsługuje **JellyfishWatchdog**
(`watchdog_app.py`) - jeden proces działający jako SYSTEM od startu
komputera (`setup_watchdog.bat`, wywoływane przez
`autostart_setup.bat`). Skrypt sprawdza instalację w Program Files i
zabezpiecza jej pliki przed zarejestrowaniem zadania, które następnie
uruchamia JellyfishPC w każdej
aktywnej sesji (rodzica i każdego dziecka) tokenem SYSTEM "przesuniętym"
do tamtej sesji - więc program ma pełny dostęp do własnych plików,
mimo że jest widoczny na pulpicie zwykłego konta.

**Ważna konsekwencja bezpieczeństwa:** JellyfishPC uruchomiony w ten
sposób działa z pełnymi uprawnieniami SYSTEM, niezależnie od tego, na
czyim pulpicie jest widoczny. Konto dziecka nadal nie ma i nie może mieć
uprawnień administratora Windows (bez zmian) - ale sam *proces*
JellyfishPC ma więcej praw niż typowy program użytkownika. Pełne
uzasadnienie tego kompromisu - i bezpieczniejsza, alternatywna wersja
(zwykły token sesji + wąski broker tylko dla `config\`) - opisane są w
komentarzu na górze `watchdog_app.py`.

`broker_server.py`/`broker_client.py` oraz stary
`2_protect_and_schedule.ps1` zostają w repo jako
fallback dla uruchomień ręcznych/deweloperskich bez Watchdoga.

---

## 📁 Struktura projektu

```
JellyfishPC/
├── main.py                 # Punkt wejścia
├── paths.py                # Stałe ścieżki danych (C:\Program Files\Jellyfish Parental Controls)
├── windows_accounts.py     # Odczyt SID / listy kont Windows, sprawdzanie i zdejmowanie uprawnień administratora
├── accounts_store.py       # Mapa: SID konta Windows -> rola (rodzic/dziecko), device_id, nazwa
├── shared_settings.py      # PIN i język - wspólne dla całego komputera
├── config_manager.py       # Statystyki/limit czasu DLA JEDNEGO konta (per SID)
├── appwrite_client.py      # Synchronizacja z Appwrite (TablesDB) + zdalne komendy dla dzieci
├── appwrite_realtime.py    # Klient Appwrite Realtime (WebSocket, bez zależności) - komendy natychmiast
├── appwrite_http.py        # HTTP (keep-alive) + logowanie sesją (klient i kreator)
├── appwrite_direct.py      # Sekrety: zaszyfrowany config, sesja, zapytania (tylko broker)
├── secret_store.py         # Szyfrowanie DPAPI sekretów
├── broker_core.py          # Logika brokera: uprawnienia, PIN, proxy do Appwrite, Realtime
├── appwrite_schema.py      # Definicja bazy: tabele, kolumny, uprawnienia
├── appwrite_wizard.py      # Kreator (okno, zgody) + ręczne wpisanie danych projektu
├── appwrite_local_oauth.py # OAuth2 + PKCE na localhost, tworzenie projektu/bazy/konta
├── timer_engine.py         # Silnik timera + ostrzeżenia (blokada tylko dla konta dziecka)
├── overlay.py               # Przezroczyste popupy tkinter
├── onboarding.py             # Kreator konfiguracji: język/Appwrite/przypisanie kont/PIN
├── game_detector.py          # Wykrywanie gier + wysyłanie Escape
├── browser_open.py           # Otwieranie linków w DOMYŚLNEJ przeglądarce zalogowanego użytkownika (apka działa jako SYSTEM)
├── tray_app.py                # Ikona tray + Panel Rodzica (w tym sekcja Dzieci)
├── install.bat                 # Instalator pakietów + folder danych w Program Files
├── start.bat                    # Uruchamianie z prawami admina
└── autostart_setup.bat          # Konfiguracja autostartu
```

Dane aplikacji (config/assets/logi/statystyki per konto) **nie** leżą już
obok plików `.py` - zawsze trafiają do `C:\Program Files\Jellyfish Parental
Controls\` (patrz sekcja *Gdzie trzymane są dane* wyżej).

---

## ❓ FAQ

**Aplikacja nie startuje?**  
→ Uruchom `install.bat` jako administrator, potem `start.bat`

**ETS2 nadal jedzie po blokadzie?**  
→ Upewnij się że `eurotrucks2.exe` lub `ets2_x64.exe` jest na liście gier w config

**Dziecko zamknęło aplikację?**  
→ Użyj `autostart_setup.bat` + zablokuj Menedżera Zadań przez Group Policy

**Chcę blokować konkretne godziny (np. od 22:00)?**  
→ Edytuj `config/settings.json` → sekcja `schedule` (TODO: GUI w kolejnej wersji)

**Jak dodać kolejne dziecko na tym samym komputerze?**  
→ Utwórz dla niego osobne konto Windows (Ustawienia → Konta → Rodzina i
inne osoby). Aplikacja rozpozna nowe konto po SID i przy pierwszym
uruchomieniu na nim zapyta tylko o rolę (bez powtarzania całego kreatora).
Możesz też od razu dodać je w głównym kreatorze, jeśli konto już istniało
w momencie instalacji.

**Dlaczego nie mogę oznaczyć konta jako "Dziecko"?**  
→ Konto ma uprawnienia administratora Windows. Konto dziecka nie może być
administratorem (mogłoby samo wyłączyć kontrolę rodzicielską) - w kreatorze
kliknij „Usuń uprawnienia administratora" przy tym koncie, albo zrób to
ręcznie w Ustawienia → Konta → Rodzina i inne osoby.

**Czy konto rodzica też jest liczone/blokowane?**  
→ Czas jest liczony (żeby statystyki działały tak samo jak u dziecka), ale
blokada ekranu nigdy się nie uruchamia dla roli „rodzic".

---

*Projekt open source - możesz modyfikować i rozwijać swobodnie.*
