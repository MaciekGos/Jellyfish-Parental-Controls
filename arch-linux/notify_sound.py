"""notify_sound.py - odtwarzanie dźwięków powiadomień poza pygame.

TimerEngine najpierw próbuje pygame.mixer (działa na Windows i na większości
Linuxów). Ten moduł jest używany dopiero wtedy, gdy pygame nie potrafi
odtworzyć pliku - brak SDL2_mixer/kodeka MP3, zajęte urządzenie audio albo
proces uruchomiony bez sesji audio (np. z usługi systemd).

Wcześniejszy fallback kończył się na `winsound.MessageBeep`, którego na
Linuxie po prostu nie ma - ImportError był połykany i powiadomienia o czasie
(15/2 min) oraz dzwonek odliczania 30→0 były **całkowicie nieme**.

Kolejność na Linuxie:
1. systemowy odtwarzacz pliku (pw-play, paplay, ffplay, mpv, mpg123),
2. wygenerowany w locie krótki sygnał WAV (gdy nie ma kodeka MP3),
3. dzwonek terminala (na wypadek braku wszystkich odtwarzaczy).
"""

import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave

import paths


def _players(path):
    """Lista dostępnych w systemie odtwarzaczy dla tego pliku.

    Kolejność jest ważna: najpierw odtwarzacze serwera dźwięku
    (PipeWire/PulseAudio), bo one zawsze kończą pracę po odtworzeniu.
    `aplay` jest na samym końcu, jako ostateczność dla czystego ALSA -
    gdy urządzenie jest zajęte przez PipeWire, `aplay` potrafi zawisnąć
    na zawsze (blokujące `open()`), przez co całe powiadomienie nigdy nie
    kończyło się i blokowało kolejne dźwięki.
    """
    candidates = (
        ("pw-play", ["pw-play", path]),
        ("paplay", ["paplay", path]),
        ("ffplay", ["ffplay", "-nodisp", "-autoexit",
                    "-loglevel", "quiet", path]),
        ("mpv", ["mpv", "--no-video", "--really-quiet", path]),
        ("mpg123", ["mpg123", "-q", path]),
        ("play", ["play", "-q", path]),
        ("aplay", ["aplay", "-q", path]),
    )
    return [cmd for exe, cmd in candidates if shutil.which(exe)]


def _run(cmd, should_stop=None, timeout=None):
    """Uruchamia odtwarzacz i czeka na koniec, dając się przerwać.

    `timeout` to twarde zabezpieczenie: jeśli odtwarzacz nie skończy
    pracy (zawieszone urządzenie audio), zabijamy go i mówimy „nie
    udało się”, żeby spróbować następnego. Bez tego jeden zawieszony
    proces blokował cały łańcuch powiadomień.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return False
    deadline = (time.monotonic() + timeout) if timeout else None

    def _kill():
        try:
            proc.terminate()
            proc.wait(timeout=1)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    try:
        while proc.poll() is None:
            if should_stop is not None and should_stop():
                _kill()
                return False
            if deadline is not None and time.monotonic() > deadline:
                _kill()
                return False
            time.sleep(0.05)
    except Exception:
        _kill()
        return False
    return proc.returncode == 0


def play_file(path, should_stop=None, timeout=45):
    """Odtwarza plik (mp3/wav) systemowym odtwarzaczem. Zwraca True, gdy
    któryś odtwarzacz faktycznie ruszył i zakończył się bez błędu.

    `timeout` to łączny budżet czasu na WSZYSTKIE próby (nie na każdy
    odtwarzacz osobno) - jedno zawieszone urządzenie audio nie może
    zablokować dźwięków na dłużej niż ten limit.
    """
    if sys.platform == "win32" or not path or not os.path.exists(path):
        return False
    deadline = time.monotonic() + timeout
    for cmd in _players(path):
        remaining = deadline - time.monotonic()
        if remaining <= 0.3:
            break
        if _run(cmd, should_stop=should_stop, timeout=remaining):
            return True
        if should_stop is not None and should_stop():
            return False
    return False


def _beep_wav(freq=880, ms=180, rate=44100):
    """Tworzy (raz) krótki sygnał WAV - fallback bez kodeka MP3."""
    path = os.path.join(
        tempfile.gettempdir(), f"jellyfishpc-beep-{int(freq)}-{int(ms)}.wav")
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return path
    frames = max(1, int(rate * ms / 1000.0))
    fade = max(1, frames // 6)
    try:
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            data = bytearray()
            for i in range(frames):
                env = 1.0
                if i < fade:
                    env = i / float(fade)
                elif i > frames - fade:
                    env = (frames - i) / float(fade)
                value = int(24000 * env * math.sin(2 * math.pi * freq * i / rate))
                data += struct.pack("<h", max(-32768, min(32767, value)))
            w.writeframes(bytes(data))
        return path
    except Exception:
        return None


def beep(times=1, should_stop=None, freq=880, ms=180):
    """Krótki sygnał awaryjny, gdy nie da się odtworzyć pliku powiadomienia.

    Każde „piśnięcie” idzie pierwszym DZIAŁAJĄCYM odtwarzaczem (nie
    wszystkimi po kolei - wcześniej ten sam sygnał grał trzy razy, a
    zawieszony `aplay` blokował całość na zawsze).
    """
    wav = _beep_wav(freq=freq, ms=ms)
    if not wav:
        return False
    players = [cmd for cmd in _players(wav)]
    if not players:
        try:
            sys.stderr.write("\a")
            sys.stderr.flush()
            return False
        except Exception:
            return False
    # Twardy limit: WAV to zwykle <1 s, ale gdy urządzenie audio milczy,
    # nie chcemy wisieć w nieskończoność.
    limit = max(3.0, (ms / 1000.0) * 3 + 1.0)
    played = False
    for _ in range(max(1, int(times))):
        if should_stop is not None and should_stop():
            break
        for cmd in players:
            if _run(cmd, should_stop=should_stop, timeout=limit):
                played = True
                break
        if not played:
            break
    return played


def warning_sound(should_stop=None, kind="warn"):
    """Wygodny skrót: dźwięk ostrzeżenia albo końca czasu z assets/."""
    name = "dzwonek.mp3" if kind == "end" else "warn.mp3"
    path = os.path.join(paths.ASSETS_DIR, name)
    # dzwonek.mp3 trwa 30 s (tick-tock) - tyle ma grać; warn.mp3 to 0,4 s.
    budget = 45 if kind == "end" else 10
    if os.path.exists(path) and play_file(path, should_stop=should_stop,
                                          timeout=budget):
        return True
    return beep(3 if kind == "end" else 1, should_stop=should_stop)
