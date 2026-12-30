"""
pin_hash.py - bezpieczne przechowywanie PIN-u rodzica.

Wcześniej: SHA-256 bez soli - 4-6 cyfr łamie się w ułamku sekundy. Teraz:
scrypt z losową solą (wolny, pamięciożerny), format
    scrypt$N$r$p$<sól b64>$<hash b64>
Stare hashe SHA-256 nadal są rozpoznawane i po pierwszym poprawnym PIN-ie
broker podmienia je na nowy format (needs_upgrade).
"""
import base64
import hashlib
import hmac
import os

_N, _R, _P = 2 ** 14, 8, 1


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def make(pin: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(h)}"


def verify(pin: str, stored: str) -> bool:
    if not stored:
        return False
    if stored.startswith("scrypt$"):
        try:
            _, n, r, p, salt, h = stored.split("$")
            calc = hashlib.scrypt(pin.encode("utf-8"), salt=base64.b64decode(salt),
                                  n=int(n), r=int(r), p=int(p), dklen=32)
            return hmac.compare_digest(calc, base64.b64decode(h))
        except Exception:
            return False
    return hmac.compare_digest(hashlib.sha256(pin.encode("utf-8")).hexdigest(), stored)


def needs_upgrade(stored: str) -> bool:
    return bool(stored) and not stored.startswith("scrypt$")
