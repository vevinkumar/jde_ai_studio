"""Kernel ports for the development tools, and their JDB implementations.

A port is a small object with the kernel calls one feature needs. The JDB implementations below load their
functions through JdbBackend.fn and work on the backend's attached session. A backend may supply its own
implementation of a port with kernel_port(name) (the offline fakes in the tests do), so the feature logic runs
without a client.

Ports:
  tables   SpecTables.rows(table, datasource, where, limit) -> [dict]; BLOB columns as raw bytes
  session  environment(), pathcode(environment), machine_name()
  bsfn     see kernel.bsfn.JdbBsfn
  ube      see kernel.ube.JdbUbe
"""
from __future__ import annotations

import ctypes as C
import decimal
import re

from . import jdb as j
from .base import EVDT, INTEGER_TYPES, KernelError

PASSED = 1
EVDT_BLOB = 18
TYPE_NAMES = {**EVDT, EVDT_BLOB: "Blob"}


def port(backend, name: str):
    """The backend's own implementation of a port, else the JDB one built on the backend's session."""
    provider = getattr(backend, "kernel_port", None)
    impl = provider(name) if provider else None
    if impl is not None:
        return impl
    if name == "tables":
        return JdbTables(backend)
    if name == "session":
        return JdbSession(backend)
    if name == "bsfn":
        from .bsfn import JdbBsfn
        return JdbBsfn(backend)
    if name == "ube":
        from .ube import JdbUbe
        return JdbUbe(backend)
    raise KernelError(f"unknown kernel port {name}")


class JDEDBBLOB(C.Structure):          # JDETYPES.H struct jdedbblob (native alignment, jdesize_t = uint32)
    _fields_ = [("lpValue", C.c_void_p), ("lSize", C.c_uint32), ("lMaxSize", C.c_uint32),
                ("lCharSize", C.c_uint32)]


class JdbSession:
    """Facts about the attached session that the base backend does not expose."""

    def __init__(self, backend):
        self.b = backend
        vp = C.c_void_p
        self._env_name = backend.fn("jdeGetUsersEnvironmentName", vp, [vp, vp])
        self._pathcode = backend.fn("jdeGetEnvironmentPathCode", C.c_int, [vp, C.c_wchar_p, C.c_wchar_p])
        self._host = backend.fn("jdeGetHostName", C.c_int, [C.c_wchar_p, C.c_size_t, C.c_int], required=False)

    def environment(self) -> str:
        p = self._env_name(self.b.henv, self.b.huser)
        return C.wstring_at(p).strip() if p else ""

    def pathcode(self, environment: str) -> str:
        buf = C.create_unicode_buffer(64)
        self._pathcode(self.b.huser, environment, buf)
        return buf.value.strip()

    def machine_name(self) -> str:
        if not self._host:
            return ""
        buf = C.create_unicode_buffer(16)
        self._host(buf, 16, 0)
        return buf.value.strip().upper()


class JdbTables:
    """Equality-filtered reads of any table in a data source, BLOB columns included (raw bytes)."""

    def __init__(self, backend):
        vp, i = C.c_void_p, C.c_int
        f = backend.fn
        self.b = backend
        self._open = f("JDB_OpenTable", i, [vp, C.c_wchar_p, C.c_uint, vp, C.c_ushort, C.c_wchar_p, C.POINTER(vp)])
        self._close = f("JDB_CloseTable", i, [vp])
        self._specs = f("JDBRS_GetTableSpecsFromHandle", i, [vp, C.POINTER(C.POINTER(j.TABLECACHE))])
        self._set_selection = f("JDB_SetSelection", i, [vp, C.POINTER(j.SELECTSTRUCT), C.c_ushort, i])
        self._select_keyed = f("JDB_SelectKeyed", i, [vp, C.c_uint, vp, C.c_short])
        self._fetch = f("JDB_Fetch", i, [vp, vp, i])
        self._col_value = f("JDB_GetTableColValue", vp, [vp, j.DBREF])
        self._parse_numeric = f("ParseNumericString", vp, [C.POINTER(j.MATH_NUMERIC), C.c_wchar_p])
        self._utime_text = f("jdeUTime_FormatUTCSpecString", C.c_short, [C.c_wchar_p, vp, C.c_uint], required=False)

    def _layout(self, h, table: str) -> list[tuple[str, str]]:
        tc = C.POINTER(j.TABLECACHE)()
        if self._specs(h, C.byref(tc)) != PASSED or not tc:
            raise KernelError(f"no column layout for {table}")
        t = tc.contents
        out = []
        for k in range(t.nNumCols):
            col = t.lpColumns[k].lpColumn.contents
            out.append((col.szDict, TYPE_NAMES.get(col.idEverestType, f"EVDT {col.idEverestType}")))
        return out

    def rows(self, table: str, datasource: str | None, where: dict | None = None, limit: int = 0) -> list[dict]:
        h = C.c_void_p()
        if self._open(self.b.huser, table, 0, None, 0, datasource, C.byref(h)) != PASSED:
            where_ds = f" in data source {datasource!r}" if datasource else ""
            raise KernelError(f"cannot open table {table}{where_ds} (unknown, or no access)")
        try:
            cols = self._layout(h, table)
            types = dict(cols)
            keep, items = [], []
            for alias, value in (where or {}).items():
                if alias not in types:
                    raise KernelError(f"{table} has no column {alias}")
                v = self._c_value(types[alias], str(value))
                keep.append(v)
                items.append(j.SELECTSTRUCT(j.DBREF(table, 0, alias), j.DBREF(), j.JDEDB_CMP["="],
                                            j.JDEDB_ANDOR_AND, C.addressof(v), 1))
            if items and self._set_selection(h, (j.SELECTSTRUCT * len(items))(*items), len(items), 0) != PASSED:
                raise KernelError(f"the kernel rejected the selection on {table}")
            if self._select_keyed(h, 0, None, 0) != PASSED:
                raise KernelError(f"the kernel could not run the selection on {table}")
            refs = [(alias, t, j.DBREF(table, 0, alias)) for alias, t in cols]
            buf = C.create_string_buffer(j.FETCH_BUFFER)
            out = []
            while self._fetch(h, buf, 0) == PASSED:
                out.append({alias: self._value(self._col_value(h, ref), t) for alias, t, ref in refs})
                if limit and len(out) >= limit:
                    break
            return out
        finally:
            self._close(h)

    def _c_value(self, t: str, v: str):
        if t == "Math Numeric":
            num = j.MATH_NUMERIC()
            self._parse_numeric(C.byref(num), v.strip() or "0")
            return num
        if t == "Character":
            return C.c_wchar(v[:1] or " ")
        if t == "String":
            return C.create_unicode_buffer(v)
        if t == "Short":
            return C.c_short(int(v))
        if t in INTEGER_TYPES:
            return C.c_int(int(v))
        if t == "Date":
            y, m, d = (int(x) for x in v.split("-"))
            return j.JDEDATE(y, m, d)
        raise KernelError(f"selection on a {t} column is not supported")

    def _value(self, p, t: str):
        if t == "Blob":
            if not p:
                return b""
            blob = JDEDBBLOB.from_address(p)
            return C.string_at(blob.lpValue, blob.lSize) if blob.lpValue and blob.lSize else b""
        if t == "UTime" and p and self._utime_text:
            out = C.create_unicode_buffer(40)
            return utc_spec_iso(out.value) if self._utime_text(out, p, 40) == 0 else ""
        return format_value(p, t)


def format_value(p, t: str) -> str:
    """A column or member value at address p as text (dates MM/DD/YYYY, numbers as decimals)."""
    if not p:
        return ""
    if t in ("String", "Text"):
        return C.wstring_at(p).rstrip()
    if t == "Character":
        return C.wstring_at(p, 1).replace("\0", "").rstrip()
    if t == "Date":
        d = j.JDEDATE.from_address(p)
        return f"{d.nMonth:02d}/{d.nDay:02d}/{d.nYear:04d}" if d.nYear else ""
    if t == "Math Numeric":
        return math_numeric_text(j.MATH_NUMERIC.from_address(p))
    if t == "Short":
        return str(C.c_short.from_address(p).value)
    if t in INTEGER_TYPES:
        return str(C.c_int.from_address(p).value)
    return f"<{t} value>"


def math_numeric_text(m) -> str:
    digits = m.String.decode("ascii") or "0"
    if m.nLength != len(m.String):
        raise KernelError("unexpected numeric layout: check the Tools release")
    value = decimal.Decimal(digits).scaleb(-m.nDecimalPosition)
    return str(-value if m.Sign == ord("-") else value)


def utc_spec_iso(text: str) -> str:
    """'UTC20261205101112' -> '2026-12-05T10:11:12Z'; a null UTime ('UTC0000...') -> ''."""
    m = re.fullmatch(r"UTC(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)", text.strip())
    if not m:
        return text.strip()
    if m.group(1) == "0000":
        return ""
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"
