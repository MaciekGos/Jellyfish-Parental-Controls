# clean_dirs.ps1 - czysci foldery budowania przed build_all.bat.
#
# Problem: jesli w dist\ lezy URUCHOMIONY JellyfishSetup-Windowsx64.exe
# (albo JellyfishPC.exe), Windows nie pozwala go skasowac - "Odmowa dostepu".
# Wtedy rmdir /s /q dist wywalalo caly build na starcie.
#
# Rozwiazanie: najpierw normalne usuwanie. To, czego nie da sie usunac,
# przenosimy (rename w obrebie dysku C:) do folderu w %TEMP%. Uruchomiony
# proces dziala dalej ze starej sciezki, a dist\ zostaje puste i build
# moze isc dalej.
#
# Uzycie: powershell -NoProfile -ExecutionPolicy Bypass -File clean_dirs.ps1 dist build

param([string[]]$Paths = @("dist", "build"))

$ErrorActionPreference = "SilentlyContinue"
$trash = Join-Path $env:TEMP ("jfix_build_trash_" + [guid]::NewGuid().ToString("N"))
$moved = 0
$warnings = 0

function Try-Remove([string]$path) {
    for ($i = 0; $i -lt 3; $i++) {
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $path)) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return (-not (Test-Path -LiteralPath $path))
}

foreach ($path in $Paths) {
    if (-not (Test-Path -LiteralPath $path)) { continue }

    if (Try-Remove $path) { continue }

    # Odsun pliki, ktorych nie da sie skasowac (np. uruchomiony .exe).
    Get-ChildItem -LiteralPath $path -Recurse -Force -File -ErrorAction SilentlyContinue | ForEach-Object {
        $file = $_.FullName
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $file)) { return }
        if (-not (Test-Path -LiteralPath $trash)) {
            New-Item -ItemType Directory -Path $trash -Force | Out-Null
        }
        Move-Item -LiteralPath $file -Destination $trash -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $file)) {
            $script:moved++
            Write-Host ("[INFO] Plik w uzyciu, odsunieto: " + $file)
        }
    }

    if (Try-Remove $path) { continue }

    $left = @(Get-ChildItem -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue)
    if ($left.Count -eq 0) {
        # Folder jest pusty, ale trzyma go uchwyt uruchomionego procesu.
        # Pusty katalog nie przeszkadza PyInstallerowi - nie jest to blad.
        Write-Host ("[INFO] Folder pusty, ale nadal trzymany przez proces: " + $path)
        continue
    }

    $warnings++
    Write-Host ("[UWAGA] Nie udalo sie usunac: " + $path + " (" + $left.Count + " elementow zostalo)")
}

if ($moved -gt 0) {
    Write-Host ("[INFO] Odsunieto " + $moved + " zablokowanych plikow do: " + $trash)
}
if ($warnings -gt 0) {
    Write-Host "[UWAGA] Zamknij uruchomione kopie programu/instalatora z tego folderu, jesli build sie nie powiedzie."
}
exit 0
