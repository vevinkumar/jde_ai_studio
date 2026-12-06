"""The AIS password in Windows Credential Manager (generic credential), bound to one AIS URL and user.

The target name holds the user and the URL; the credential's comment and user name repeat them, and a password is
only handed out for the exact URL and user it was saved for. The password is never written to a file.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
CRED_MAX_CREDENTIAL_BLOB_SIZE = 5 * 512
ERROR_NOT_FOUND = 1168
TARGET_PREFIX = "JDE AI Studio/AIS/"


class CredentialError(Exception):
    """The credential store cannot be used or refused the request."""


class CREDENTIALW(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def normalize_url(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def target_name(url: str, user: str) -> str:
    return f"{TARGET_PREFIX}{(user or '').strip().upper()}@{normalize_url(url)}"


class Advapi32:
    """The three advapi32 functions the store uses (CredWriteW, CredReadW, CredFree)."""

    def __init__(self):
        dll = ctypes.WinDLL("advapi32", use_last_error=True)
        self.CredWriteW = dll.CredWriteW
        self.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        self.CredWriteW.restype = wintypes.BOOL
        self.CredReadW = dll.CredReadW
        self.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
        self.CredReadW.restype = wintypes.BOOL
        self.CredFree = dll.CredFree
        self.CredFree.argtypes = [ctypes.c_void_p]
        self.CredFree.restype = None

    @staticmethod
    def last_error() -> int:
        return ctypes.get_last_error()


class WindowsCredentialStore:
    """read/write of the AIS password through an Advapi32-like object (injectable for tests)."""

    def __init__(self, api=None):
        self._api = api

    @property
    def api(self):
        if self._api is None:
            if os.name != "nt":
                raise CredentialError("Windows Credential Manager is only available on Windows")
            self._api = Advapi32()
        return self._api

    def write(self, url: str, user: str, password: str) -> str:
        if not (normalize_url(url) and user and password):
            raise CredentialError("URL, user and password are all needed")
        blob = password.encode("utf-16-le")
        if len(blob) > CRED_MAX_CREDENTIAL_BLOB_SIZE:
            raise CredentialError("the password is too long for Credential Manager")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        target = target_name(url, user)
        cred = CREDENTIALW(Flags=0, Type=CRED_TYPE_GENERIC, TargetName=target, Comment=normalize_url(url),
                           CredentialBlobSize=len(blob),
                           CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
                           Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=user.strip().upper())
        if not self.api.CredWriteW(ctypes.byref(cred), 0):
            raise CredentialError(f"CredWriteW failed (error {self.api.last_error()})")
        return target

    def read(self, url: str, user: str) -> str | None:
        """The password saved for exactly this URL and user, or None."""
        if not (normalize_url(url) and user):
            return None
        p = ctypes.POINTER(CREDENTIALW)()
        if not self.api.CredReadW(target_name(url, user), CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
            err = self.api.last_error()
            if err == ERROR_NOT_FOUND:
                return None
            raise CredentialError(f"CredReadW failed (error {err})")
        try:
            c = p.contents
            if (c.Comment or "") != normalize_url(url) or (c.UserName or "").upper() != user.strip().upper():
                return None
            if not c.CredentialBlobSize:
                return None
            return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
        finally:
            self.api.CredFree(p)


class MemoryCredentialStore:
    """In-process store with the same interface, for tests and offline demos."""

    def __init__(self):
        self.items: dict = {}

    def write(self, url: str, user: str, password: str) -> str:
        if not (normalize_url(url) and user and password):
            raise CredentialError("URL, user and password are all needed")
        target = target_name(url, user)
        self.items[target] = password
        return target

    def read(self, url: str, user: str) -> str | None:
        return self.items.get(target_name(url, user))


_default = None


def default_store():
    """The store the runner uses: Windows Credential Manager (replaceable with set_default_store for tests)."""
    global _default
    if _default is None:
        _default = WindowsCredentialStore()
    return _default


def set_default_store(store) -> None:
    global _default
    _default = store
