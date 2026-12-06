"""Data types: the names event rules store (idEVDT / dataType), their data dictionary ids, C types and sizes.

Layouts from different sources spell types differently ("Character", "Math Numeric", "Date", "Integer", EVDT
numbers). er_type() maps every spelling onto the event rule name.
"""
from __future__ import annotations

import re

STRING, CHAR, MATH, DATE, INT, ID, UTIME = "String", "Char", "MathNumeric", "JDEDate", "Int", "ID", "JDE UTime"
ER_TYPES = (STRING, CHAR, MATH, DATE, INT, ID, UTIME)

# data dictionary data type (F9210 OWTP, EVDT) -> event rule type
EVDT = {1: CHAR, 2: STRING, 20: STRING, 9: MATH, 11: DATE, 15: INT, 3: INT, 5: INT, 7: ID, 55: UTIME}

_NAMES = {
    "string": STRING, "text": STRING, "varstring": STRING, "char": CHAR, "character": CHAR,
    "mathnumeric": MATH, "math numeric": MATH, "numeric": MATH, "number": MATH, "jdedate": DATE, "date": DATE,
    "int": INT, "integer": INT, "short": INT, "long": INT, "id": ID, "utime": UTIME, "jde utime": UTIME,
    "jdeutime": UTIME,
}

# member name prefix (sz, mn, jd, c, id, n, ut) of data structure members and variables
PREFIX = {STRING: "sz", CHAR: "c", MATH: "mn", DATE: "jd", INT: "n", ID: "id", UTIME: "ut"}
PREFIX_TYPES = {v: k for k, v in PREFIX.items()}
_PREFIX_RE = re.compile(r"(sz|mn|jd|id|ut|c|n)[A-Z0-9_]")

# C types of data structure members and table / view header members
C_TYPES = {STRING: "JCHAR", CHAR: "JCHAR", MATH: "MATH_NUMERIC", DATE: "JDEDATE", INT: "int", ID: "ID",
           UTIME: "JDEUTIME"}
# bytes of a fixed-size value in a data structure / version blob / C struct (String: 2 * (length + 1))
FIXED_SIZE = {CHAR: 2, MATH: 50, DATE: 6, INT: 4, ID: 4, UTIME: 16}


def er_type(value: object) -> str | None:
    """Event rule type name of any spelling or EVDT number; None when unknown or empty."""
    if value is None or value == "":
        return None
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        return EVDT.get(int(value))
    return _NAMES.get(str(value).strip().lower())


def type_from_field(name: str) -> str | None:
    """Type from the Hungarian prefix of a member name (szName String, mnAmount MathNumeric, ...)."""
    m = _PREFIX_RE.match(name or "")
    return PREFIX_TYPES[m.group(1)] if m else None


def value_size(typ: str, length: int | None) -> int:
    """Bytes of a value: String 2 * (length + 1), the fixed sizes otherwise."""
    if typ == STRING:
        if not isinstance(length, int) or length < 1:
            raise ValueError("a String needs its length")
        return 2 * (length + 1)
    return FIXED_SIZE[typ]


def c_name(dd: str) -> str:
    """Data dictionary alias as used in C names: @ -> _1, # -> _2, $ -> _3."""
    return dd.replace("@", "_1").replace("#", "_2").replace("$", "_3")
