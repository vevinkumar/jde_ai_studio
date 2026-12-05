"""File version of a Windows binary (Win32 version resource)."""
from __future__ import annotations

import ctypes as C
import re
import sys


class VS_FIXEDFILEINFO(C.Structure):
    _fields_ = [("dwSignature", C.c_uint32), ("dwStrucVersion", C.c_uint32),
                ("dwFileVersionMS", C.c_uint32), ("dwFileVersionLS", C.c_uint32),
                ("dwProductVersionMS", C.c_uint32), ("dwProductVersionLS", C.c_uint32),
                ("dwFileFlagsMask", C.c_uint32), ("dwFileFlags", C.c_uint32), ("dwFileOS", C.c_uint32),
                ("dwFileType", C.c_uint32), ("dwFileSubtype", C.c_uint32),
                ("dwFileDateMS", C.c_uint32), ("dwFileDateLS", C.c_uint32)]


def file_version(path: str) -> str | None:
    """'a.b.c.d' from the binary's fixed file info, or None when unavailable."""
    if sys.platform != "win32":
        return None
    ver = C.WinDLL("version.dll")
    size = ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    buf = C.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(path, 0, size, buf):
        return None
    ptr, length = C.c_void_p(), C.c_uint()
    if not ver.VerQueryValueW(buf, "\\", C.byref(ptr), C.byref(length)) or not ptr.value:
        return None
    info = VS_FIXEDFILEINFO.from_address(ptr.value)
    ms, ls = info.dwFileVersionMS, info.dwFileVersionLS
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def tools_release_from(version: str | None) -> str | None:
    """The version if it reads as a Tools release (9.x.y...), else None. Some client binaries carry a generic
    file version (e.g. 1.0.0.1) that says nothing about the release."""
    if version and re.fullmatch(r"9\.\d+\.\d+(\.\d+)*", version):
        return version
    return None
