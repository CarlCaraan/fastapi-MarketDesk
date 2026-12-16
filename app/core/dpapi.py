"""Current-user Windows DPAPI; never substitute plaintext storage."""
import ctypes
from ctypes import wintypes
import sys

_UI_FORBIDDEN = 0x1
_SYSTEM32 = 0x800  # LOAD_LIBRARY_SEARCH_SYSTEM32
_BYTE_POINTER = ctypes.POINTER(ctypes.c_ubyte)


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', _BYTE_POINTER)]


def _transform(data: bytes, entropy: bytes, *, protect: bool) -> bytes:
    if sys.platform != 'win32':
        raise OSError('Windows DPAPI unavailable')
    crypt32 = ctypes.WinDLL('crypt32.dll', winmode=_SYSTEM32)
    local_free = ctypes.WinDLL('kernel32.dll', winmode=_SYSTEM32).LocalFree
    local_free.argtypes = [wintypes.HLOCAL]
    local_free.restype = wintypes.HLOCAL

    crypt = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    # The second argument is optional (description or output description).
    crypt.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                      ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    crypt.restype = wintypes.BOOL

    source_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    entropy_buffer = (ctypes.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    source = _Blob(len(data), source_buffer)
    context = _Blob(len(entropy), entropy_buffer)
    output = _Blob()
    try:
        # Omit CRYPTPROTECT_LOCAL_MACHINE: ciphertext belongs to this user profile.
        if not crypt(ctypes.byref(source), None, ctypes.byref(context), None, None,
                     _UI_FORBIDDEN, ctypes.byref(output)) or not output.pbData or not output.cbData:
            raise OSError('Windows DPAPI operation failed')
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.memset(source_buffer, 0, len(data))
        if output.pbData:
            if not protect:
                ctypes.memset(output.pbData, 0, output.cbData)
            local_free(ctypes.cast(output.pbData, wintypes.HLOCAL))


def encrypt(data: bytes, entropy: bytes) -> bytes:
    return _transform(data, entropy, protect=True)


def decrypt(data: bytes, entropy: bytes) -> bytes:
    return _transform(data, entropy, protect=False)
