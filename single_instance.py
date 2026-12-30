import ctypes
import os


def acquire_instance_mutex(kernel32=None, set_last_error=None,
                           get_last_error=None):
    if kernel32 is None:
        if os.name != "nt":
            return True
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
