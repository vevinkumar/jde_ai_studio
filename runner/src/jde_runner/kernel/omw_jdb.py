"""Row writes through the JDB API with row layouts taken from the path code's table headers.

A table header (<path code>\\include64\\<table>.h) declares the row as `typedef struct { ... } F9210;` and each
index key as `KEY<n>_F9210`. Members carry a two-letter table prefix (frdtai); without it they are the column
aliases (dtai). Structures use native alignment on 64-bit, like the headers.

parse_header() and struct_classes() are pure; JdbTables does the kernel calls. Values are exchanged as
{member: value}: text for JCHAR arrays, one character for JCHAR, decimal text for MATH_NUMERIC, YYYY-MM-DD for
JDEDATE, int for ID / int.
"""
from __future__ import annotations

import ctypes as C
import datetime as dt
import re
from pathlib import Path

from .base import KernelError
from .jdb import JDEDATE, MATH_NUMERIC

PASSED = 1
TYPEDEF = re.compile(r"typedef\s+struct\s*\w*\s*\{(.*?)\}\s*(\w+)", re.S)
MEMBER = re.compile(r"^\s*(\w+)\s+(\w+)\s*(?:\[\s*(\d+)\s*\])?\s*;", re.M)
KINDS = {"JCHAR": "char", "MATH_NUMERIC": "number", "JDEDATE": "date", "ID": "id", "int": "int"}


def parse_header(text: str) -> dict:
    """{struct name: [(member without prefix, kind, length)]} of a table header. kind: char (JCHAR, length 0),
    string (JCHAR[n], length n including the terminator), number, date, id, int."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    out = {}
    for body, name in TYPEDEF.findall(text):
        fields = []
        for typ, member, n in MEMBER.findall(body):
            kind = KINDS.get(typ)
            if kind is None:
                raise KernelError(f"{name}.{member}: member type {typ} is not supported")
            if kind == "char" and n:
                kind = "string"
            elif n:
                raise KernelError(f"{name}.{member}: arrays of {typ} are not supported")
            fields.append((member[2:].lower(), kind, int(n or 0)))
        out[name.upper()] = fields
    return out


_CTYPE = {"char": C.c_wchar, "number": MATH_NUMERIC, "date": JDEDATE, "id": C.c_uint, "int": C.c_int}


def struct_class(name: str, fields: list) -> type:
    cfields = [(m, C.c_wchar * n if kind == "string" else _CTYPE[kind]) for m, kind, n in fields]
    return type(name, (C.Structure,), {"_fields_": cfields})


def to_date(value) -> dt.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.date):
        return value
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError(f"{value!r} is not a date (YYYY-MM-DD or MM/DD/YYYY)")


def to_number(value, where: str) -> str:
    """Decimal text of a numeric value; text that is not a number is refused (it would parse to a wrong value)."""
    v = str(value if value is not None else "").strip() or "0"
    if re.search(r"[^\d.,+\- ]", v) or not re.search(r"\d", v):
        raise ValueError(f"{where}: {v!r} is not a number")
    return v


class Layout:
    """Row and key layouts of one table, from its header text."""

    def __init__(self, table: str, header_text: str):
        self.table = table.upper()
        structs = parse_header(header_text)
        if self.table not in structs:
            raise KernelError(f"the header of {self.table} declares no struct {self.table}")
        self.fields = structs[self.table]
        self.row_class = struct_class(self.table, self.fields)
        self.keys = {int(m.group(1)): f for n, f in structs.items()
                     if (m := re.fullmatch(rf"KEY(\d+)_{self.table}", n))}
        self._key_classes = {}

    def key_fields(self, index: int) -> list:
        if index not in self.keys:
            raise KernelError(f"{self.table} has no index {index}")
        return self.keys[index]

    def key_class(self, index: int) -> type:
        if index not in self._key_classes:
            self._key_classes[index] = struct_class(f"KEY{index}_{self.table}", self.key_fields(index))
        return self._key_classes[index]


class JdbTables:
    """Keyed selects, inserts, updates and deletes on the signed-in session (the environment's data sources)."""

    def __init__(self, backend, include_dir: Path):
        self.b = backend
        self.include_dir = Path(include_dir)
        self._layouts: dict[str, Layout] = {}
        vp, i, u = C.c_void_p, C.c_int, C.c_uint
        f = backend.fn
        self._open = f("JDB_OpenTable", i, [vp, C.c_wchar_p, u, vp, C.c_ushort, C.c_wchar_p, C.POINTER(vp)])
        self._close = f("JDB_CloseTable", i, [vp])
        self._select_keyed = f("JDB_SelectKeyed", i, [vp, u, vp, C.c_short])
        self._fetch = f("JDB_Fetch", i, [vp, vp, i])
        self._fetch_keyed = f("JDB_FetchKeyed", i, [vp, u, vp, C.c_short, vp, i])
        self._insert = f("JDB_InsertTable", i, [vp, C.c_wchar_p, u, vp])
        self._update = f("JDB_UpdateTable", i, [vp, C.c_wchar_p, u, u, vp, C.c_short, vp])
        self._delete = f("JDB_DeleteTable", i, [vp, C.c_wchar_p, u, u, vp, C.c_short])
        self._parse = f("ParseNumericString", vp, [C.POINTER(MATH_NUMERIC), C.c_wchar_p])
        self._format = f("FormatMathNumeric", i, [C.c_wchar_p, C.POINTER(MATH_NUMERIC)])

    # -- layouts ----------------------------------------------------------------------------------------------
    def layout(self, table: str) -> Layout:
        t = table.upper()
        if t not in self._layouts:
            path = self.include_dir / f"{t.lower()}.h"
            try:
                text = path.read_text(encoding="latin-1")
            except OSError:
                raise KernelError(f"no header for {t} ({path}); restore the table's PAR or build it first") from None
            self._layouts[t] = Layout(t, text)
        return self._layouts[t]

    def columns(self, table: str) -> list:
        return list(self.layout(table).fields)

    def key_columns(self, table: str, index: int = 1) -> list[str]:
        return [m for m, _, _ in self.layout(table).key_fields(index)]

    # -- values -------------------------------------------------------------------------------------------------
    def _put(self, obj, table: str, member: str, kind: str, length: int, value) -> None:
        where = f"{table}.{member.upper()}"
        if kind == "char":
            setattr(obj, member, (str(value) if value not in (None, "") else " ")[:1])
        elif kind == "string":
            v = "" if value is None else str(value)
            if len(v) >= length:
                raise ValueError(f"{where}: {v!r} is longer than {length - 1} characters")
            setattr(obj, member, v)
        elif kind == "number":
            self._parse(C.byref(getattr(obj, member)), to_number(value, where))
        elif kind == "date":
            d = to_date(value)
            setattr(obj, member, JDEDATE(d.year, d.month, d.day) if d else JDEDATE())
        else:
            setattr(obj, member, int(value or 0))

    def _get(self, obj, member: str, kind: str):
        v = getattr(obj, member)
        if kind == "number":
            buf = C.create_unicode_buffer(64)
            self._format(buf, C.byref(v))
            return buf.value.strip()
        if kind == "date":
            return f"{v.nYear:04d}-{v.nMonth:02d}-{v.nDay:02d}" if v.nYear else ""
        return v

    def _row(self, lay: Layout, values: dict, base=None, strict: bool = True):
        row = base if base is not None else lay.row_class()
        known = {m for m, _, _ in lay.fields}
        unknown = sorted(set(values) - known)
        if unknown and strict:
            raise ValueError(f"{lay.table} has no column {', '.join(u.upper() for u in unknown)}")
        for m, kind, n in lay.fields:
            if m in values:
                self._put(row, lay.table, m, kind, n, values[m])
            elif base is None:
                self._put(row, lay.table, m, kind, n, None)
        return row

    def _key(self, lay: Layout, index: int, key_vals) -> tuple:
        fields = lay.key_fields(index)
        if len(key_vals) > len(fields):
            raise ValueError(f"index {index} of {lay.table} has {len(fields)} key columns")
        k = lay.key_class(index)()
        for (m, kind, n), v in zip(fields, key_vals):
            self._put(k, lay.table, m, kind, n, v)
        return k

    def _as_dict(self, lay: Layout, row) -> dict:
        return {m: self._get(row, m, kind) for m, kind, _ in lay.fields}

    # -- calls --------------------------------------------------------------------------------------------------
    def _open_table(self, table: str, index: int) -> C.c_void_p:
        h = C.c_void_p()
        if self._open(self.b.huser, table, index, None, 0, None, C.byref(h)) != PASSED:
            raise KernelError(f"cannot open table {table}")
        return h

    def select(self, table: str, key_vals, index: int = 1, limit: int = 0) -> list[dict]:
        """Rows whose index key starts with key_vals (all rows when key_vals is empty)."""
        lay = self.layout(table)
        key = self._key(lay, index, list(key_vals))
        h = self._open_table(lay.table, index)
        rows = []
        try:
            if self._select_keyed(h, index, C.byref(key) if key_vals else None, len(key_vals)) != PASSED:
                return rows
            r = lay.row_class()
            while (not limit or len(rows) < limit) and self._fetch(h, C.byref(r), 0) == PASSED:
                rows.append(self._as_dict(lay, r))
                r = lay.row_class()
        finally:
            self._close(h)
        return rows

    def insert(self, table: str, values: dict, strict: bool = True) -> None:
        """Insert one row. Columns not given are blank / zero; strict=False ignores values for columns the
        table does not have (audit columns given to every table)."""
        lay = self.layout(table)
        row = self._row(lay, values, strict=strict)
        h = self._open_table(lay.table, 0)
        try:
            rc = self._insert(h, lay.table, 0, C.byref(row))
        finally:
            self._close(h)
        if rc != PASSED:
            raise KernelError(f"{lay.table} insert failed (rc {rc}; see the client's jde.log)")

    def update(self, table: str, index: int, key_vals, values: dict) -> None:
        """Fetch the row with the full key, apply values and update it."""
        lay = self.layout(table)
        key = self._key(lay, index, list(key_vals))
        h = self._open_table(lay.table, index)
        try:
            row = lay.row_class()
            if self._fetch_keyed(h, index, C.byref(key), len(key_vals), C.byref(row), 0) != PASSED:
                raise KernelError(f"no {lay.table} row with key {list(key_vals)}")
            self._row(lay, values, row)
            rc = self._update(h, lay.table, 0, index, C.byref(key), len(key_vals), C.byref(row))
        finally:
            self._close(h)
        if rc != PASSED:
            raise KernelError(f"{lay.table} update failed (rc {rc}; see the client's jde.log)")

    def delete(self, table: str, index: int, key_vals) -> None:
        """Delete the rows whose index key starts with key_vals; fails when rows remain."""
        lay = self.layout(table)
        if not key_vals:
            raise ValueError("a delete needs key values")
        key = self._key(lay, index, list(key_vals))
        h = self._open_table(lay.table, index)
        try:
            rc = self._delete(h, lay.table, 0, index, C.byref(key), len(key_vals))
        finally:
            self._close(h)
        if rc != PASSED and self.select(table, key_vals, index, 1):
            raise KernelError(f"{lay.table} delete {list(key_vals)} failed (rc {rc})")
