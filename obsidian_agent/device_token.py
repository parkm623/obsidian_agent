"""Protect a public install's OAuth grant with Windows current-user DPAPI."""
import ctypes
from ctypes import wintypes
import os


_UI_FORBIDDEN = 0x01
_SYSTEM32 = 0x0800
_FAILED = 'Windows user token protection failed'


class _Blob(ctypes.Structure):
    _fields_ = [('length', wintypes.DWORD), ('data', ctypes.c_void_p)]


def _transform(value, *, decrypt):
    if os.name != 'nt' or not isinstance(value, bytes) or not 0 < len(value) <= 0xffffffff:
        raise ValueError(_FAILED)
    try:
        api = ctypes.WinDLL('crypt32.dll', winmode=_SYSTEM32)
        transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
        transform.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                              ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob))
        transform.restype = wintypes.BOOL
        free = ctypes.WinDLL('kernel32.dll', winmode=_SYSTEM32).LocalFree
        free.argtypes = (ctypes.c_void_p,)
        free.restype = ctypes.c_void_p
        source = ctypes.create_string_buffer(value, len(value))
        data = _Blob(len(value), ctypes.addressof(source))
        result = _Blob()
        try:
            # Use the current account. Never set CRYPTPROTECT_LOCAL_MACHINE.
            ok = transform(ctypes.byref(data), None, None, None, None, _UI_FORBIDDEN, ctypes.byref(result))
            if not ok or not result.data or not result.length:
                raise ValueError(_FAILED)
            return ctypes.string_at(result.data, result.length)
        finally:
            ctypes.memset(source, 0, len(value))
            if result.data:
                ctypes.memset(result.data, 0, result.length)
                free(result.data)
    except (AttributeError, OSError, OverflowError, ValueError, ctypes.ArgumentError):
        raise ValueError(_FAILED) from None


def protect(data: bytes) -> bytes:
    return _transform(data, decrypt=False)


def unprotect(ciphertext: bytes) -> bytes:
    return _transform(ciphertext, decrypt=True)
