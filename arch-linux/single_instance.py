import ctypes
import os


def _linux_lock_path():
    """Bezpieczna ścieżka locka: prywatny katalog runtime użytkownika.

    Wcześniej był to `/tmp/jellyfishpc-<uid>.lock` (0644, otwierany z `open()`),
    więc inny użytkownik mógł podstawić symlink albo trzymać flock i blokować
    start aplikacji. Preferujemy `$XDG_RUNTIME_DIR` (0700, właściciel uid),
    potem `/run/user/<uid>`, a w ostateczności katalog tymczasowy - ale plik
    i tak otwieramy z O_NOFOLLOW i sprawdzamy właściciela.
    """
    uid = os.getuid()
    candidates = []
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        candidates.append(runtime)
    candidates.append(f"/run/user/{uid}")
    for directory in candidates:
        try:
            st = os.stat(directory)
            if (st.st_uid == uid and not (st.st_mode & 0o022)
                    and os.path.isdir(directory)):
                return os.path.join(directory, "jellyfishpc.lock")
        except OSError:
            continue
    import tempfile
    return os.path.join(tempfile.gettempdir(), f"jellyfishpc-{uid}.lock")


def _acquire_linux_lock():
    """Jedna instancja na sesję użytkownika (flock na pliku w runtime)."""
    import fcntl
    import stat

    path = _linux_lock_path()
    flags = (os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC)
    fd = None
    try:
        fd = os.open(path, flags, 0o600)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            os.close(fd)
            return None
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("ascii"))
        # Trzymamy fd (i flock) do końca życia procesu.
        return os.fdopen(fd, "r+")
    except (OSError, IOError):
        if fd is not None:
            try:
                os.close(fd)
            except Exception:
                pass
        return None


def acquire_instance_mutex(kernel32=None, set_last_error=None,
                           get_last_error=None):
    if kernel32 is None:
        if os.name != "nt":
            return _acquire_linux_lock()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        set_last_error = ctypes.set_last_error
        get_last_error = ctypes.get_last_error

    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    create_mutex.restype = ctypes.c_void_p
    set_last_error(0)
    handle = create_mutex(None, False, "Local\\JellyfishPCAppSingleton")
    if not handle:
        raise ctypes.WinError(get_last_error())
    if get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle
