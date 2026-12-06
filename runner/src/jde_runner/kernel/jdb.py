"""Backend over the JDB C API of the signed-in E1 fat client (Windows, 64-bit Python).

Structures follow the 64-bit client headers, which are built with native alignment.
"""
from __future__ import annotations

import ctypes as C
import decimal
import os
import re
import sys
from typing import Iterator, Sequence

from .base import EVDT, INTEGER_TYPES, ColRef, Column, Condition, KernelError
from .winver import file_version, tools_release_from

JDEDB_PASSED = 1
JDEDB_CMP = {"<=": 0, ">=": 1, "=": 2, "<": 3, ">": 4, "!=": 5}      # db_defines.h
JDEDB_ANDOR_AND, JDEDB_ANDOR_OR = 0, 1
FETCH_BUFFER = 1 << 20

NID = C.c_wchar * 11


class DBREF(C.Structure):                      # dbrefspec.h, with the native-alignment padding member (JDENV.H)
    _fields_ = [("szTable", NID), ("idInstance", C.c_uint), ("szDict", NID), ("pad", C.c_void_p)]


class SELECTSTRUCT(C.Structure):               # JDEKSTRT.H
    _fields_ = [("Item1", DBREF), ("Item2", DBREF), ("nCmp", C.c_int), ("nAndOr", C.c_int),
                ("lpValue", C.c_void_p), ("nValues", C.c_ushort)]


class JDEDATE(C.Structure):                    # JDETYPES.H
    _fields_ = [("nYear", C.c_short), ("nMonth", C.c_short), ("nDay", C.c_short)]


class MATH_NUMERIC(C.Structure):               # JDETYPES.H
    _fields_ = [("String", C.c_char * 33), ("Sign", C.c_ubyte), ("EditCode", C.c_char),
                ("nDecimalPosition", C.c_short), ("nLength", C.c_short), ("wFlags", C.c_ushort),
                ("szCurrency", C.c_char * 4), ("nCurrencyDecimals", C.c_short), ("nPrecision", C.c_short)]


class COLUMNCACHE(C.Structure):                # JDEKSTRT.H, leading members
    _fields_ = [("szDict", NID), ("szSystemCode", C.c_wchar * 5), ("idEverestType", C.c_uint),
                ("nLength", C.c_uint), ("nDecimals", C.c_ushort), ("nDispDecimals", C.c_ushort)]


class MAINCOLUMN(C.Structure):                 # JDEKSTRT.H
    _fields_ = [("szSQLName", C.c_wchar * 31), ("cSpecial", C.c_wchar), ("lpColumn", C.POINTER(COLUMNCACHE)),
                ("bColHasSecurity", C.c_int)]


class TABLECACHE(C.Structure):                 # JDEKSTRT.H, leading members
    _fields_ = [("szTable", NID), ("lAddedSize", C.c_uint32), ("nNumIndex", C.c_ushort),
                ("szSQLTableName", C.c_wchar * 31), ("nNumCols", C.c_ushort), ("hNode", C.c_void_p),
                ("lpGlobalIndex", C.c_void_p), ("lpColumns", C.POINTER(MAINCOLUMN))]


class JdbBackend:
    """Attached E1 session. Feature modules may load further kernel functions with fn(name, restype, argtypes)
    and use henv / huser; system_bin is the client's bin64 folder."""

    def __init__(self, system_bin: str):
        self.system_bin = system_bin
        if sys.platform != "win32":
            raise KernelError("the jdb backend needs Windows and an E1 fat client")
        if C.sizeof(C.c_void_p) != 8:
            raise KernelError("the jdb backend needs 64-bit Python")
        kernel = os.path.join(system_bin, "jdekrnl.dll")
        if not os.path.exists(kernel):
            raise KernelError(f"jdekrnl.dll not found in {system_bin}")
        os.add_dll_directory(system_bin)
        os.environ["PATH"] = system_bin + os.pathsep + os.environ.get("PATH", "")
        os.chdir(system_bin)
        self.release = tools_release_from(file_version(kernel))
        self._libs = [C.WinDLL(os.path.join(system_bin, n)) for n in ("jdekrnl.dll", "jdel.dll")
                      if os.path.exists(os.path.join(system_bin, n))]
        vp, i = C.c_void_p, C.c_int
        f = self.fn
        self._init_env = f("JDB_InitEnv", i, [C.POINTER(vp)])
        self._init_user = f("JDB_InitUser", i, [vp, C.POINTER(vp), C.c_wchar_p, i])
        self._open_table = f("JDB_OpenTable", i, [vp, C.c_wchar_p, C.c_uint, vp, C.c_ushort, C.c_wchar_p,
                                                  C.POINTER(vp)])
        self._open_view = f("JDB_OpenView", i, [vp, C.c_wchar_p, C.c_wchar_p, C.POINTER(vp)])
        self._close_table = f("JDB_CloseTable", i, [vp])
        self._close_view = f("JDB_CloseView", i, [vp], required=False) or self._close_table
        self._table_specs = f("JDBRS_GetTableSpecsFromHandle", i, [vp, C.POINTER(C.POINTER(TABLECACHE))])
        self._set_selection = f("JDB_SetSelection", i, [vp, C.POINTER(SELECTSTRUCT), C.c_ushort, i])
        self._select_keyed = f("JDB_SelectKeyed", i, [vp, C.c_uint, vp, C.c_short])
        self._fetch = f("JDB_Fetch", i, [vp, vp, i])
        self._col_value = f("JDB_GetTableColValue", vp, [vp, DBREF])
        self._free_user = f("JDB_FreeUser", i, [vp])
        self._free_env = f("JDB_FreeEnv", i, [vp])
        self._parse_numeric = f("ParseNumericString", vp, [C.POINTER(MATH_NUMERIC), C.c_wchar_p])
        self._utime_text = f("jdeUTime_FormatUTCSpecString", C.c_short, [C.c_wchar_p, vp, C.c_uint],
                             required=False)
        self._env_name = f("jdeGetUsersEnvironmentName", vp, [vp, vp], required=False)
        self._glossary = f("jdeGetGlossaryText", vp, [C.c_wchar_p, C.c_wchar_p, i], required=False)
        self._free_glossary = f("jdeFreeGlossaryText", i, [vp], required=False)
        self.henv, self.huser = vp(), vp()
        if self._init_env(C.byref(self.henv)) != JDEDB_PASSED:
            raise KernelError("could not attach to the E1 session: is the fat client signed in on this machine?")
        if self._init_user(self.henv, C.byref(self.huser), None, 0) != JDEDB_PASSED:
            self._free_env(self.henv)
            raise KernelError("could not start a user session on the E1 kernel")

    def fn(self, name, restype, argtypes, required=True):
        for lib in self._libs:
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.restype, fn.argtypes = restype, argtypes
                return fn
        if required:
            raise KernelError(f"kernel function {name} not found")
        return None

    # -- session -------------------------------------------------------------------------------------------------
    def session_info(self) -> dict:
        env = None
        if self._env_name:
            p = self._env_name(self.henv, self.huser)
            env = C.wstring_at(p).strip() if p else None
        return {"environment": env, "release": self.release}

    def close(self) -> None:
        if self.huser:
            self._free_user(self.huser)
            self.huser = C.c_void_p()
        if self.henv:
            self._free_env(self.henv)
            self.henv = C.c_void_p()

    # -- reads ---------------------------------------------------------------------------------------------------
    def _open(self, name: str, is_view: bool, datasource: str | None) -> C.c_void_p:
        h = C.c_void_p()
        rc = (self._open_view(self.huser, name, datasource, C.byref(h)) if is_view else
              self._open_table(self.huser, name, 0, None, 0, datasource, C.byref(h)))
        if rc != JDEDB_PASSED:
            kind = "business view" if is_view else "table"
            where = f" in data source {datasource!r}" if datasource else ""
            raise KernelError(f"cannot open {kind} {name}{where} (unknown, or no access)")
        return h

    def columns(self, table: str, datasource: str | None) -> list[Column]:
        h = self._open(table, False, datasource)
        try:
            tc = C.POINTER(TABLECACHE)()
            if self._table_specs(h, C.byref(tc)) != JDEDB_PASSED or not tc:
                raise KernelError(f"no column layout for {table}")
            t = tc.contents
            out = []
            for k in range(t.nNumCols):
                main = t.lpColumns[k]
                col = main.lpColumn.contents
                out.append(Column(alias=col.szDict, type=EVDT.get(col.idEverestType, f"EVDT {col.idEverestType}"),
                                  length=col.nLength, decimals=col.nDecimals, sql_name=main.szSQLName))
            return out
        finally:
            self._close_table(h)

    def select(self, name: str, is_view: bool, groups: Sequence[Sequence[Condition]],
               refs: Sequence[ColRef], datasource: str | None) -> Iterator[tuple[str, ...]]:
        h = self._open(name, is_view, datasource)
        try:
            keep, items = [], []
            for g, group in enumerate(groups):
                for k, cond in enumerate(group):
                    value = self._c_value(cond)
                    keep.append(value)
                    link = JDEDB_ANDOR_OR if g and not k else JDEDB_ANDOR_AND
                    items.append(SELECTSTRUCT(_dbref(cond.ref), DBREF(), JDEDB_CMP[cond.op], link,
                                              C.addressof(value), 1))
            if items and self._set_selection(h, (SELECTSTRUCT * len(items))(*items), len(items), 0) != JDEDB_PASSED:
                raise KernelError(f"the kernel rejected the selection on {name}")
            if self._select_keyed(h, 0, None, 0) != JDEDB_PASSED:
                raise KernelError(f"the kernel could not run the selection on {name}")
            out_refs = [(r.type, _dbref(r)) for r in refs]
            buf = C.create_string_buffer(FETCH_BUFFER)
            while self._fetch(h, buf, 0) == JDEDB_PASSED:
                yield tuple(self._text(self._col_value(h, d), t) for t, d in out_refs)
        finally:
            (self._close_view if is_view else self._close_table)(h)

    def glossary(self, item: str) -> str | None:
        if not self._glossary:
            return None
        p = self._glossary(item, None, ord("H"))
        if not p:
            return None
        try:
            return C.wstring_at(p).strip() or None
        finally:
            if self._free_glossary:
                self._free_glossary(p)

    # -- value conversion ----------------------------------------------------------------------------------------
    def _c_value(self, cond: Condition):
        t, v = cond.ref.type, cond.value
        if t == "Date":
            y, m, d = (int(x) for x in v.split("-"))
            return JDEDATE(y, m, d)
        if t == "Math Numeric":
            num = MATH_NUMERIC()
            self._parse_numeric(C.byref(num), v)
            return num
        if t == "Character":
            return C.c_wchar(v[:1] or " ")
        if t == "String":
            return C.create_unicode_buffer(v)
        if t == "Short":
            return C.c_short(int(v))
        if t in INTEGER_TYPES:
            return C.c_int(int(v))
        raise KernelError(f"filtering on a {t} column ({cond.ref.alias}) is not supported")

    def _text(self, p, t: str) -> str:
        if not p:
            return ""
        if t in ("String", "Text"):
            return C.wstring_at(p).rstrip()
        if t == "Character":
            return C.wstring_at(p, 1).replace("\0", "").rstrip()
        if t == "Date":
            d = JDEDATE.from_address(p)
            return f"{d.nYear:04d}-{d.nMonth:02d}-{d.nDay:02d}" if d.nYear else ""
        if t == "Math Numeric":
            m = MATH_NUMERIC.from_address(p)
            digits = m.String.decode("ascii") or "0"
            if m.nLength != len(m.String):
                raise KernelError("unexpected numeric layout: check the Tools release")
            value = decimal.Decimal(digits).scaleb(-m.nDecimalPosition)
            return str(-value if m.Sign == ord("-") else value)
        if t == "Short":
            return str(C.c_short.from_address(p).value)
        if t in INTEGER_TYPES:
            return str(C.c_int.from_address(p).value)
        if t == "UTime" and self._utime_text:
            return _utime_iso(self._utime_text, p)
        return f"<{t} value>"


def _dbref(ref: ColRef) -> DBREF:
    return DBREF(ref.table, ref.instance, ref.alias)


def _utime_iso(fmt, p) -> str:
    out = C.create_unicode_buffer(40)
    if fmt(out, p, 40) != 0:
        return "<invalid UTime>"
    m = re.fullmatch(r"UTC(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)", out.value.strip())
    if not m:
        return out.value.strip()
    if m.group(1) == "0000":
        return ""
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"
