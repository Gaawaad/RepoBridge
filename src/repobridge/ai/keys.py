"""Keep API keys in Windows Credential Manager. Elsewhere they last until RepoBridge closes.

Keys never go into the database, the log or a project.
"""

from __future__ import annotations

import sys

from ..errors import AppError

_session: dict[str, str] = {}


def _target(provider: str) -> str:
    return f"RepoBridge:{provider}"


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _GENERIC, _LOCAL_MACHINE, _NOT_FOUND = 1, 2, 1168

    class _Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    _api = ctypes.WinDLL("advapi32", use_last_error=True)
    _api.CredWriteW.argtypes = (ctypes.POINTER(_Credential), wintypes.DWORD)
    _api.CredWriteW.restype = wintypes.BOOL
    _api.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.POINTER(ctypes.POINTER(_Credential)))
    _api.CredReadW.restype = wintypes.BOOL
    _api.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    _api.CredDeleteW.restype = wintypes.BOOL
    _api.CredFree.argtypes = (ctypes.c_void_p,)
    _api.CredFree.restype = None

    PERMANENT = True

    def _write(target: str, key: str) -> None:
        blob = key.encode("utf-8")
        entry = _Credential(Type=_GENERIC, TargetName=target, CredentialBlobSize=len(blob),
                            CredentialBlob=ctypes.create_string_buffer(blob, len(blob)), Persist=_LOCAL_MACHINE,
                            UserName="RepoBridge")
        if not _api.CredWriteW(ctypes.byref(entry), 0):
            raise AppError("Windows could not store the API key: "
                           f"{ctypes.FormatError(ctypes.get_last_error()).strip()}")

    def _read(target: str) -> str:
        found = ctypes.POINTER(_Credential)()
        if not _api.CredReadW(target, _GENERIC, 0, ctypes.byref(found)):
            return ""
        try:
            entry = found.contents
            return ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode("utf-8", "replace")
        finally:
            _api.CredFree(found)

    def _delete(target: str) -> None:
        if not _api.CredDeleteW(target, _GENERIC, 0) and ctypes.get_last_error() != _NOT_FOUND:
            raise AppError("Windows could not remove the API key: "
                           f"{ctypes.FormatError(ctypes.get_last_error()).strip()}")
else:
    PERMANENT = False

    def _write(target: str, key: str) -> None:
        _session[target] = key

    def _read(target: str) -> str:
        return _session.get(target, "")

    def _delete(target: str) -> None:
        _session.pop(target, None)


def store(provider: str, key: str) -> None:
    key = key.strip()
    if not key or len(key) > 1000 or not key.isascii() or not key.isprintable() or " " in key:
        raise AppError("This does not look like an API key.")
    _write(_target(provider), key)


def load(provider: str) -> str:
    return _read(_target(provider))


def forget(provider: str) -> None:
    _delete(_target(provider))
