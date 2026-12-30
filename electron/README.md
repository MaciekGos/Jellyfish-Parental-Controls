# JellyfishPC - Electron (scaffold UI)

To jest **pierwszy etap** migracji panelu rodzica i konfiguratora z Tkinter
na Electron. Logika (konta Windows, Appwrite, broker, watchdog) **pozostaje
w Pythonie** - Electron jest wyłącznie warstwą UI i komunikuje się z
istniejącym backendem przez proces potomny (`backend/python_ipc.py`,
protokół JSON-lines).

## Uruchomienie (dev)

```bash
cd electron
npm install
npm start
```

Wymagania: Node 18+, Python 3.11 z zainstalowanymi zależnościami projektu
(`pip install -r ../requirements.txt`).

## Co działa w scaffoldzie

- `main.js` uruchamia `backend/python_ipc.py` i trzyma go jako proces potomny.
- Okna: **Panel rodzica** (`renderer/panel.html`) i **Konfigurator**
  (`renderer/onboarding.html`), otwierane przez `window.jellyfish.openWindow`.
- Mostek IPC: `window.jellyfish.invoke(method, params)` → Python.
- Metody backendu: `ping`, `accounts.*`, `windows.*`, `appwrite.*`
  (lista dzieci, usuwanie dziecka, tworzenie dziecka, konta Windows, status bazy).

## Co jeszcze trzeba zmigrować (następne kroki)

1. **Panel rodzica** - pełne karty dzieci (rozwijanie, limity, czas, komendy),
   edycja limitów, wysyłanie komend, scalanie urządzeń, naprawa schematu.
2. **Konfigurator** - kroki 1-3 (język, baza Appwrite, przypisanie ról
   kont Windows, wybór dziecka z bazy, konflikty nazw, synchronizacja).
3. **Integracja z tray** - zastąpienie `pystray` ikoną w zasobniku
   (Electron `Tray`) albo pozostawienie Pythona jako demona i otwieranie
   okien Electrona na żądanie.
4. **Budowanie** - dodać krok w `build_all.bat` pakujący `electron/`
   (np. `electron-builder`) obok PyInstaller.
5. **Uprawnienia** - procesy działające jako dziecko korzystają z brokera;
   backend Electrona powinien być uruchamiany z odpowiednim kontekstem
   (rodzic) i komunikować się z brokerem, nie omijać go.

## Uwagi

- `node_modules/` jest ignorowane przez `.gitignore`.
- Nie usuwaj istniejącej aplikacji Tkinter (`tray_app.py`, `onboarding.py`)
  do czasu zakończenia migracji - obie wersje mogą współistnieć.
