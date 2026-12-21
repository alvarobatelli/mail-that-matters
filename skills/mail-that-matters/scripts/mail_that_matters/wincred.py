"""Windows Credential Manager through ctypes (advapi32). Safe to import on any OS.

Nothing here touches the Windows API until a function is called, so the module loads
on macOS and Linux too; there the functions simply fail.
"""
import ctypes
from functools import lru_cache

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
CRED_MAX_CREDENTIAL_BLOB_SIZE = 5 * 512
ERROR_NOT_FOUND = 1168


@lru_cache(maxsize=1)
def _api():
    """Build the structures and the typed function table on first use (Windows only)."""
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    pcred = ctypes.POINTER(CREDENTIAL)
    advapi32.CredWriteW.argtypes = [pcred, wintypes.DWORD]
    advapi32.CredWriteW.restype = wintypes.BOOL
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pcred),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi32.CredDeleteW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    advapi32.CredFree.restype = None
    return advapi32, CREDENTIAL, pcred


def _fail() -> OSError:
    """The error for the last failed call. Carries the system's message, never a secret."""
    return OSError(ctypes.WinError(ctypes.get_last_error()))


def write(target: str, user: str, password: str) -> bool:
    """Save a generic credential; the secret is stored as UTF-16, as Windows tools expect.

    False when the secret is empty or too big for Credential Manager (nothing was tried);
    OSError when Windows refuses the write.
    """
    blob = password.encode("utf-16-le")
    if not blob or len(blob) > CRED_MAX_CREDENTIAL_BLOB_SIZE:
        return False
    advapi32, credential_type, _ = _api()
    buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = credential_type()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.UserName = user
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    if not advapi32.CredWriteW(ctypes.byref(cred), 0):
        raise _fail()
    return True


def read(target: str) -> str | None:
    """The stored secret, or None when there is none. Any other failure raises OSError."""
    advapi32, _, pcred = _api()
    found = pcred()
    if not advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        if ctypes.get_last_error() == ERROR_NOT_FOUND:
            return None
        raise _fail()
    try:
        size = found.contents.CredentialBlobSize
        raw = ctypes.string_at(found.contents.CredentialBlob, size) if size else b""
    finally:
        advapi32.CredFree(found)
    try:
        return raw.decode("utf-16-le") or None
    except UnicodeDecodeError:
        return None


def delete(target: str) -> bool:
    """True if removed, False if there was nothing. Any other failure raises OSError."""
    advapi32, _, _ = _api()
    if advapi32.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == ERROR_NOT_FOUND:
        return False
    raise _fail()
