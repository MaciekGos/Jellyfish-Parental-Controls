# Zasady pracy w tym projekcie (JellyfishPC)

## Budowanie po każdej zmianie

Po każdej zmianie w kodzie (Python, Electron/JS, CSS, assety) **zawsze przebuduj projekt przez `build_all.bat`** — nie tylko py_compile/node --check.

Na tej maszynie (Windows, Git Bash) `cmd.exe /c build_all.bat` kończy się błędem „not recognized”, dlatego uruchamiaj przez PowerShell:

```bash
powershell.exe -NoProfile -Command "& '.\build_all.bat' /no-pause"
```

- Sprawdź kod wyjścia (`build_exit=0`) i pojawienie się nowych plików w `dist/`:
  - `dist\JellyfishPC\JellyfishPC.exe`
  - `dist\JellyfishSetup-Windowsx64.exe`
- Build jest długi (kilka minut) — ustaw odpowiednio długi timeout.
- Instalatora nie instaluj automatycznie; użytkownik sam uruchamia `dist\JellyfishSetup-Windowsx64.exe` (zainstalowana kopia w `C:\Program Files\Jellyfish Parental Controls` nie aktualizuje się sama).
- `arch-linux/` ma własny, osobny proces budowania — nie buduj go przez `build_all.bat`.

## Uwagi techniczne

- Logi Electrona: `%TEMP%\JellyfishPC_electron.log`; log aplikacji: `app_debug.log`.
- Test IPC backendu bez instalacji:
  ```bash
  printf '{"id":1,"method":"ping","params":{}}\n' | JELLYFISHPC_DATA_ROOT=<tmp> ./dist/JellyfishPC/JellyfishPC.exe --ipc-backend
  ```
