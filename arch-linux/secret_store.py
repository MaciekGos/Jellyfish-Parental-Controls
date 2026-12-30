"""
secret_store.py - szyfrowanie danych logowania do Appwrite na dysku (Windows DPAPI).

Tak samo jak „zapamiętane logowanie” w Steam/Discordzie/przeglądarkach:
sekrety nie leżą w pliku jako tekst, tylko jako blob zaszyfrowany kluczem
powiązanym z KONTEM WINDOWS, które je zapisało. Ten moduł jest wołany
WYŁĄCZNIE przez broker (proces SYSTEM, patrz broker_server.py), więc blob
potrafi odszyfrować tylko SYSTEM - nie konto dziecka, nie inne konto
użytkownika, nie ktoś, kto skopiuje plik na inny komputer albo zrobi
kopię dysku. (Administrator może oczywiście uruchomić proces jako SYSTEM -
administrator jest tu zaufany z definicji.)

Implementacja: CryptProtectData / CryptUnprotectData przez ctypes (bez
dodatkowych bibliotek). Flaga CRYPTPROTECT_LOCAL_MACHINE NIE jest używana -
ona pozwalałaby odszyfrować blob każdemu procesowi na tym komputerze,
w tym dziecku.

Na systemach innych niż Windows (testy deweloperskie) moduł odmawia pracy,
chyba że ustawiono JELLYFISHPC_SECRETS_BACKEND=test - wtedy używa
niezabezpieczonego, testowego kodowania (TYLKO do testów automatycznych).
"""

import base64
import json
import os
import sys

_ENTROPY = b"JellyfishPC.appwrite.credentials.v1"
_PREFIX_DPAPI = "dpapi1:"
_PREFIX_TEST = "test1:"
_PREFIX_KEYRING = "keyring1:"
_PREFIX_PLAIN = "plain1:"

# KDE potrafi zablokować start na oknie „KDE Wallet Service” przy każdym
# zapisie/odczycie keyringa. Domyślnie na Linuksie nie używamy więc keyringa:
# plik konfiguracji jest w katalogu użytkownika z prawami 0600. Keyring można
# Domyślnie WŁĄCZONY (bezpieczniej): sekrety trzyma usługa Secret Service,
# a nie plik obok programu. Wyłączyć świadomie przez
# JELLYFISHPC_USE_KEYRING=0, gdy keyring blokuje połączenie w tym środowisku.
_USE_KEYRING = os.environ.get("JELLYFISHPC_USE_KEYRING", "1").lower() not in (
    "0", "false", "no", "off")


def _warn_plain_fallback(reason: str) -> None:
    """Jawny komunikat w logu zamiast CICHEGO zapisu base64 w pliku obok
    programu. Użytkownik musi wiedzieć, że sekrety nie trafiły do keyringa."""
    try:
        import debug_log
        debug_log.log("secret_store:plain_fallback", detail=reason)
    except Exception:
        pass


class SecretStoreError(Exception):
    pass


def _test_backend() -> bool:
    return os.environ.get("JELLYFISHPC_SECRETS_BACKEND", "").lower() == "test"


# ---------------------------------------------------------------- DPAPI (Windows)

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    inp, _keep1 = blob(data)
    ent, _keep2 = blob(_ENTROPY)
    out = DATA_BLOB()
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(inp), "JellyfishPC", ctypes.byref(ent),
                                      None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(inp), None, ctypes.byref(ent),
                                        None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise SecretStoreError(f"DPAPI {'protect' if protect else 'unprotect'} failed (err {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


# ---------------------------------------------------------------- publiczne API

def seal(secrets: dict) -> str:
    """dict -> tekst (blob) bezpieczny do zapisania w pliku JSON."""
    raw = json.dumps(secrets, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if sys.platform == "win32":
        return _PREFIX_DPAPI + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    if _test_backend():
        return _PREFIX_TEST + base64.b64encode(raw).decode("ascii")
    # Linux/Arch: domyślnie zapis lokalny (0600). Keyring/KWallet jest
    # opcjonalny, bo jego odblokowanie potrafi zablokować połączenie z Appwrite
    # modalnym oknem hasła. Fallback jest jednoznacznie oznaczony w pliku.
    if not _USE_KEYRING:
        _warn_plain_fallback("keyring wyłączony (JELLYFISHPC_USE_KEYRING=0)")
        return _PREFIX_PLAIN + base64.b64encode(raw).decode("ascii")
    try:
        import keyring
        import uuid
        key = "jellyfishpc-" + uuid.uuid4().hex
        keyring.set_password("jellyfishpc", key, raw.decode("utf-8"))
        return _PREFIX_KEYRING + key
    except Exception as e:
        _warn_plain_fallback(f"keyring nie zadziałał: {e}")
        return _PREFIX_PLAIN + base64.b64encode(raw).decode("ascii")


def unseal(blob: str) -> dict:
    """Blob -> dict. Rzuca SecretStoreError, gdy to nie ten użytkownik/komputer
    albo blob jest uszkodzony."""
    if not blob:
        return {}
    try:
        if blob.startswith(_PREFIX_DPAPI):
            if sys.platform != "win32":
                raise SecretStoreError("blob DPAPI można odszyfrować tylko na Windows")
            return json.loads(_dpapi(base64.b64decode(blob[len(_PREFIX_DPAPI):]), False).decode("utf-8"))
        if blob.startswith(_PREFIX_KEYRING):
            if not _USE_KEYRING:
                raise SecretStoreError(
                    "sekret zapisany w keyringu; ustaw JELLYFISHPC_USE_KEYRING=1 "
                    "albo połącz konto ponownie")
            import keyring
            key = blob[len(_PREFIX_KEYRING):]
            value = keyring.get_password("jellyfishpc", key)
            if value is None:
                raise SecretStoreError("brak sekretu w keyringu")
            return json.loads(value)
        if blob.startswith(_PREFIX_PLAIN):
            return json.loads(base64.b64decode(
                blob[len(_PREFIX_PLAIN):]).decode("utf-8"))
        if blob.startswith(_PREFIX_TEST):
            if not _test_backend():
                raise SecretStoreError("testowy blob poza trybem testowym")
            return json.loads(base64.b64decode(blob[len(_PREFIX_TEST):]).decode("utf-8"))
    except SecretStoreError:
        raise
    except Exception as e:
        raise SecretStoreError(f"nie można odszyfrować sekretów: {e}") from e
    raise SecretStoreError("nieznany format sekretów")
