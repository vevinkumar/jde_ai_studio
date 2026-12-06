"""Business functions: data structure layout from the BSFN header and the DSTMPL spec, values in and out, and the
jdeCallObject call through the signed-in session.

The C layout comes from the member's header: struct tagDS<template> in <member>.h under the path code's include
or include64 folder, or in a system header (kernel functions, e.g. JDEKSTRT.H), or in the checked-in PAR of the
OMW repository when the header is not on this client. Members are matched to the DSTMPL spec for the data item
alias, required flag and in/out type.
"""
from __future__ import annotations

import ctypes as C
import datetime as dt
import glob
import os
import re
import time

from .base import KernelError
from .jdb import JDEDATE, MATH_NUMERIC

RESULT = {0: "success", 1: "warning", 2: "error"}
IO = {0: "", 1: "I", 2: "O", 3: "IO"}
MEMBER = re.compile(r"(?:unsigned\s+)?(\w+)\s+(\*+)?\s*(\w+)\s*(?:\[\s*(\d+)\s*\])?\s*;")
COMMENT = re.compile(r"/\*.*?\*/|//.*")


class BsfnError(KernelError):
    """The function, its header or a value is not usable."""


def scalar_types() -> dict:
    """C type in a header -> (ctypes type, value kind). long is 32-bit in the 64-bit Windows client (LLP64)."""
    return {"JCHAR": (C.c_wchar, "Character"), "MATH_NUMERIC": (MATH_NUMERIC, "Math Numeric"),
            "JDEDATE": (JDEDATE, "Date"), "ID": (C.c_uint, "Integer"), "int": (C.c_int, "Integer"),
            "BOOL": (C.c_int, "Integer"), "long": (C.c_int32, "Integer"), "short": (C.c_short, "Short")}


# -- DSTMPL spec (JDBRS_GetDSTMPLSpecs), 64-bit natural alignment ------------------------------------------------
class DSHDR(C.Structure):
    _fields_ = [("lVarLen", C.c_uint), ("idFormatNum", C.c_uint), ("szDsTmplName", C.c_wchar * 11),
                ("nTemplateType", C.c_short), ("szShortTemplateName", C.c_wchar * 15),
                ("szTemplateName", C.c_wchar * 61), ("szOwner", C.c_wchar * 11), ("szSystemCode", C.c_wchar * 5),
                ("idItemNext", C.c_uint), ("nDtlCount", C.c_short), ("nCommentCount", C.c_short),
                ("nPageTitleCount", C.c_short), ("ulLengthVersData", C.c_uint), ("pad", C.c_void_p)]


class DSDTL(C.Structure):
    _fields_ = [("idFormatNum", C.c_uint), ("idItem", C.c_uint), ("nPage", C.c_short), ("nDisplaySeq", C.c_short),
                ("wCopyWord", C.c_ushort), ("idDsPrompt", C.c_uint), ("szDict", C.c_wchar * 11),
                ("bRequired", C.c_ubyte), ("bIOType", C.c_ubyte), ("szDataItem", C.c_wchar * 31),
                ("dwDsStyle", C.c_uint), ("ulOffsetInVersData", C.c_uint), ("ulLengthInVersData", C.c_uint),
                ("pad", C.c_void_p)]


class DSTMPL(C.Structure):
    _fields_ = [("hdr", C.POINTER(DSHDR)), ("dtl", C.POINTER(DSDTL)), ("c", C.c_void_p), ("p", C.c_void_p)]


# -- errors collected by jdeCallObject ----------------------------------------------------------------------------
BHVRCOM_LPERROR = 208      # offset of BHVRCOM.lpError in the 64-bit client layout


class SRVERR(C.Structure):          # JDEKSTRT.H tagSERVER_ERROR (leading members)
    _fields_ = [("pErrorList", C.c_void_p), ("totalError", C.c_int), ("totalWarning", C.c_int)]


class SRVERRITEM(C.Structure):      # JDEKSTRT.H tagSERVER_ERROR_LIST
    _fields_ = [("idItem", C.c_uint), ("lpzError", C.c_void_p), ("lpszSubText", C.c_void_p), ("szFile", C.c_void_p),
                ("nLine", C.c_int), ("errorLevel", C.c_wchar)]


def template_member(d) -> dict:
    """One DSDTL record as a dict."""
    return {"item": d.idItem, "name": d.szDataItem.strip(), "alias": d.szDict.strip(),
            "required": d.bRequired == 2, "io": IO.get(d.bIOType, str(d.bIOType)),
            "vers_length": d.ulLengthInVersData}


class JdbBsfn:
    """The 'bsfn' port on the JDB session."""

    def __init__(self, backend):
        self.b = backend
        vp = C.c_void_p
        f = backend.fn
        self._tmpl = f("JDBRS_GetDSTMPLSpecs", C.c_int, [vp, C.c_wchar_p, C.POINTER(C.POINTER(DSTMPL))])
        self._parse = f("ParseNumericString", vp, [C.POINTER(MATH_NUMERIC), C.c_wchar_p])
        self._create = f("jdeCreateBusinessFunctionParms", C.c_int, [vp, C.POINTER(vp), C.POINTER(vp)])
        self._free = f("jdeFreeBusinessFunctionParms", None, [vp, vp])
        self._call = f("jdeCallObject", C.c_uint, [C.c_wchar_p, vp, vp, vp, vp, vp, C.c_int, C.c_wchar_p,
                                                   C.c_wchar_p, C.c_int])
        self._first = f("jdeListGetFirstEx", vp, [vp, C.POINTER(vp)])
        self._next = f("jdeListGetNextEx", vp, [vp, C.POINTER(vp)])

    def ds_template(self, name: str) -> list[dict] | None:
        pp = C.POINTER(DSTMPL)()
        if self._tmpl(self.b.huser, name, C.byref(pp)) != 1 or not pp:
            return None
        return [template_member(pp.contents.dtl[k]) for k in range(pp.contents.hdr.contents.nDtlCount)]

    def parse_numeric(self, target, text: str) -> None:
        self._parse(C.byref(target), text)

    def call(self, function: str, ds) -> dict:
        """jdeCallObject without a form; errors come from BHVRCOM.lpError (a SERVER_ERROR list)."""
        vp = C.c_void_p
        bc, lpv = vp(), vp()
        if not self._create(self.b.huser, C.byref(bc), C.byref(lpv)):
            raise BsfnError("jdeCreateBusinessFunctionParms failed")
        try:
            start = time.time()
            rc = self._call(function, None, bc, lpv, C.byref(ds), None, 0, None, None, 0)
            seconds = round(time.time() - start, 2)
            errors = []
            se = C.c_void_p.from_address(bc.value + BHVRCOM_LPERROR).value
            if se:
                srv = SRVERR.from_address(se)
                total = srv.totalError + srv.totalWarning
                node = vp()
                d = self._first(srv.pErrorList, C.byref(node)) if srv.pErrorList and 0 < total < 1000 else None
                while d and len(errors) < min(total, 50):
                    e = SRVERRITEM.from_address(d)
                    errors.append({"code": C.wstring_at(e.lpzError).strip() if e.lpzError else "",
                                   "member_id": e.idItem,
                                   "level": {"1": "error", "2": "warning"}.get(e.errorLevel, e.errorLevel),
                                   "subtext": C.wstring_at(e.lpszSubText).strip() if e.lpszSubText else ""})
                    d = self._next(srv.pErrorList, C.byref(node))
        finally:
            self._free(bc, lpv)
        return {"return_code": int(rc), "seconds": seconds, "errors": errors}


# -- headers ------------------------------------------------------------------------------------------------------
def ds_body(text: str, dsname: str) -> str | None:
    """Member block of struct tagDS<dsname>. Business function headers write 'typedef struct tagDSX {...} DSX;';
    kernel headers write 'struct tagDSX {...};' with the typedef elsewhere. tagDSD0000065A does not match
    D0000065."""
    if "tagDS" + dsname not in text:
        return None
    m = re.search(r"(?:typedef\s+)?struct\s+tagDS" + re.escape(dsname) + r"\s*\{(.*?)\}", text, re.S)
    return m.group(1) if m else None


def header_files(member: str, include_dirs: list[str], system_include: str | None) -> list[str]:
    """Candidate headers in search order: <member>.h in each include folder, the system headers, then every
    header of the include folders."""
    h = member.lower() + ".h"
    files = [os.path.join(d, h) for d in include_dirs]
    if system_include:
        files += sorted(glob.glob(os.path.join(system_include, "*.h")))
    for d in include_dirs:
        files += sorted(glob.glob(os.path.join(d, "*.h")))
    return list(dict.fromkeys(files))


def find_ds_body(files: list[str], dsname: str):
    """(file, member block) of struct tagDS<dsname> in the first file defining it, else (None, None)."""
    for f in files:
        if not os.path.isfile(f):
            continue
        with open(f, encoding="latin-1") as fh:
            body = ds_body(fh.read(), dsname)
        if body is not None:
            return f, body
    return None, None


def parse_members(body: str, where: str = "header") -> list[dict]:
    """Members of a struct body: name, c_type, kind, ctype (ctypes type), array length."""
    scalars = scalar_types()
    out = []
    for line in body.splitlines():
        line = COMMENT.sub("", line).strip()
        if not line:
            continue
        m = MEMBER.fullmatch(line)
        if not m:
            raise BsfnError(f"cannot read member line {line!r} in {where}")
        ctype, ptr, name, n = m.groups()
        if ptr:
            ct, kind = C.c_void_p, "Pointer"
        elif ctype not in scalars:
            raise BsfnError(f"member {name}: type {ctype} is not supported")
        elif n:
            if ctype != "JCHAR":
                raise BsfnError(f"member {name}: arrays of {ctype} are not supported")
            ct, kind = C.c_wchar * int(n), "String"
        else:
            ct, kind = scalars[ctype]
        out.append({"name": name, "c_type": ctype + (ptr or "") + (f"[{n}]" if n else ""), "kind": kind,
                    "ctype": ct, "chars": int(n) if n else None})
    if not out:
        raise BsfnError(f"no members in {where}")
    return out


def struct_type(dsname: str, members: list[dict]):
    """The ctypes structure of a data structure (natural alignment, as the 64-bit client is built)."""
    return type("DS" + dsname, (C.Structure,), {"_fields_": [(m["name"], m["ctype"]) for m in members]})


# -- values -------------------------------------------------------------------------------------------------------
def parse_date(text: str):
    s = text.strip()
    if not s:
        return JDEDATE()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%Y%m%d"):
        try:
            d = dt.datetime.strptime(s, fmt)
            return JDEDATE(d.year, d.month, d.day)
        except ValueError:
            pass
    raise BsfnError(f"bad date {text!r} (use MM/DD/YYYY or YYYY-MM-DD)")


def set_member(ds, member: dict, value, parse_numeric) -> None:
    """Set one member from text. parse_numeric(target MATH_NUMERIC, text) fills a numeric member."""
    kind, name = member["kind"], member["name"]
    value = "" if value is None else str(value)
    if kind == "String":
        n = member["chars"]
        if len(value) > n - 1:
            raise BsfnError(f"{name}: value longer than {n - 1} characters")
        setattr(ds, name, value)
    elif kind == "Character":
        if len(value) > 1:
            raise BsfnError(f"{name}: one character expected")
        setattr(ds, name, value or " ")
    elif kind == "Math Numeric":
        v = value.strip() or "0"
        if not re.fullmatch(r"[-+]?\d+(\.\d+)?", v):
            raise BsfnError(f"{name}: number expected, got {value!r}")
        parse_numeric(getattr(ds, name), v)
    elif kind == "Date":
        setattr(ds, name, parse_date(value))
    elif kind in ("Integer", "Short"):
        try:
            setattr(ds, name, int(value.strip() or "0"))
        except ValueError:
            raise BsfnError(f"{name}: whole number expected, got {value!r}") from None
    else:
        raise BsfnError(f"{name}: {kind} members cannot be set")


def read_members(ds, members: list[dict]) -> dict:
    """Every non-pointer member as text."""
    from .dev_tables import format_value
    base = C.addressof(ds)
    out = {}
    for m in members:
        if m["kind"] == "Pointer":
            continue
        offset = getattr(type(ds), m["name"]).offset
        out[m["name"]] = format_value(base + offset, m["kind"])
    return out


def resolve_inputs(members: list[dict], values: dict) -> dict:
    """{member name: value} from names or data item aliases; an alias used by two members is refused."""
    names = {m["name"]: m for m in members}
    by_alias: dict[str, list[str]] = {}
    for m in members:
        if m.get("alias"):
            by_alias.setdefault(m["alias"].upper(), []).append(m["name"])
    out = {}
    for key, value in values.items():
        if key in names:
            out[key] = value
            continue
        hits = by_alias.get(str(key).upper(), [])
        if len(hits) != 1:
            what = "ambiguous" if hits else "unknown"
            raise BsfnError(f"{what} member {key!r}; members: {', '.join(names)}")
        out[hits[0]] = value
    return out
