"""Batch versions and local UBE runs: processing option values (F983051.PODATA), version data selection from the
central RDA specs, jdeLaunchUBE on this client, and the local print queue.

PODATA is UTF-16 text "<v1>|<v2>|...\\0<format>|<template>|<id1>|<id2>|...\\0\\0" with one value per PO template
member in item order (blank String/Character/Date " ", blank Math Numeric "0", Date YYYYMMDD).
A local run uses jdeLaunchUBE with szHostName "LOCAL": synchronous, with the version's saved processing options,
data selection and sequence, and the local specs. Its output goes to the print queue as
<report>_<version>_D<yymmdd>_T<hhmmssmmm>.<ext>.
"""
from __future__ import annotations

import ctypes as C
import datetime as dt
import os
import re
import xml.etree.ElementTree as ET

from .base import KernelError
from .jdb import JDEDATE, MATH_NUMERIC

W = C.c_wchar
PASSED = 1
LOCAL_RUN = re.compile(r"^(R\w+?)_(\w+?)_(D\d{6}_T\d+)\.(\w+)$", re.I)
SERVER_FILE = re.compile(r"^(R\w+?)_(\w+?)_(\d+)_(\w+?)\.(\w+)$", re.I)
OUTPUT_EXT = (".pdf", ".csv", ".log", ".txt", ".xml")


class BLOB(C.Structure):            # JDETYPES.H jdedbblob; natural alignment in the 64-bit client
    _fields_ = [("lpValue", C.c_void_p), ("lSize", C.c_uint), ("lMaxSize", C.c_uint), ("lCharSize", C.c_uint)]


class F983051(C.Structure):         # <pathcode>\include64\f983051.h (versions)
    _fields_ = [("pid", W * 11), ("vers", W * 11), ("reportid", C.c_uint), ("versionid", C.c_uint),
                ("jd", W * 51), ("excl", W), ("user", W * 11), ("vcd", JDEDATE), ("ved", JDEDATE),
                ("proptmid", C.c_uint), ("poid", C.c_uint), ("opcr", W), ("vlistmode", C.c_int),
                ("vertxtid", C.c_uint), ("chkoutsts", W), ("chkoutdat", JDEDATE), ("usr0", W * 11),
                ("vrsavail", W), ("enhv", W * 11), ("mkey", W * 16), ("podata", BLOB), ("dstnm", W * 11),
                ("vcc1", W * 4), ("vcc2", W * 4), ("vcc3", W * 4), ("vcc4", W * 4), ("vcc5", W * 4),
                ("frmtstr", W * 255)]


class KEY1_F983051(C.Structure):    # f983051.h index 1 (PID, VERS)
    _fields_ = [("pid", W * 11), ("vers", W * 11)]


class UBEVAR(C.Structure):          # JDEKSTRT.H struct tagUBEVAR (natural alignment)
    _fields_ = [("szReport", W * 11), ("szVersion", W * 11), ("szMachineKey", W * 16), ("szEnhv", W * 11),
                ("szUser", W * 21), ("szPwd", W * 21), ("szRole", W * 11), ("szHostName", W * 80),
                ("idRunTime", C.c_uint), ("bSynchFlag", C.c_int), ("bPreview", C.c_int),
                ("bBatchFlag", C.c_int), ("nStatusFlag1", C.c_int), ("nStatusFlag2", C.c_int),
                ("szError", W * 25), ("szLogFileName", W * 126), ("nDebugLevel", C.c_ushort),
                ("bRDAUBEFlag", C.c_int), ("fp", C.c_void_p), ("hUser", C.c_void_p), ("cProcOptFlag", W),
                ("nPageCount", C.c_uint), ("mnJobNum", MATH_NUMERIC), ("zReportFlags", C.c_uint),
                ("szPOTemplateName", W * 11), ("szJobQueue", W * 11), ("nLimitRowsValue", C.c_int),
                ("bJDELog", C.c_int), ("bJDEDebugLog", C.c_int), ("szMenuSysCode", W * 5),
                ("szPrinter", W * 31)]


KERNEL_NET = 0      # JDB kernel type of the signed-in client; the UBE engine skips database output for a tool caller


class JdbUbe:
    """The 'ube' port on the JDB session."""

    def __init__(self, backend):
        self.b = backend
        vp, i = C.c_void_p, C.c_int
        f = backend.fn
        self._open = f("JDB_OpenTable", i, [vp, C.c_wchar_p, C.c_uint, vp, C.c_ushort, C.c_wchar_p, C.POINTER(vp)])
        self._close = f("JDB_CloseTable", i, [vp])
        self._fetch_keyed = f("JDB_FetchKeyed", i, [vp, C.c_uint, vp, C.c_short, vp, i])

    def version_po(self, report: str, version: str):
        """(PO template, PODATA text) of a version, or None when the version is not in F983051."""
        vp = C.c_void_p
        h = vp()
        if self._open(self.b.huser, "F983051", 1, None, 0, None, C.byref(h)) != PASSED:
            raise KernelError("cannot open F983051")
        try:
            key, row = KEY1_F983051(report, version), F983051()
            if self._fetch_keyed(h, 1, C.byref(key), 2, C.byref(row), 0) != PASSED:
                return None
            b = row.podata
            text = C.wstring_at(b.lpValue, b.lSize // 2) if b.lpValue and b.lSize else ""
            return row.dstnm.strip(), text
        finally:
            self._close(h)

    def launch_local(self, report: str, version: str, environment: str, machine: str) -> int:
        """jdeLaunchUBE on this client (data source override LOCAL), synchronous and without prompts."""
        vp, i = C.c_void_p, C.c_int
        f = self.b.fn
        calloc = f("jdeCallocInternalV", vp, [C.c_size_t, C.c_size_t, C.c_char_p, i])
        launch = f("jdeLaunchUBE", i, [vp, vp, vp])
        set_kernel = f("JDB_SetKernelType", i, [i])
        p = calloc(1, C.sizeof(UBEVAR), b"jde_runner", 0)       # jdeLaunchUBE frees the UBEVAR: jdeAlloc memory
        if not p:
            raise KernelError("jdeCallocInternalV failed")
        u = UBEVAR.from_address(p)
        u.szReport, u.szVersion, u.szMachineKey, u.szEnhv = report, version, machine, environment
        u.szHostName = "LOCAL"
        u.bSynchFlag, u.bBatchFlag, u.bPreview = 1, 1, 0
        set_kernel(KERNEL_NET)
        return int(launch(self.b.huser, p, None))


# -- processing options -------------------------------------------------------------------------------------------
def po_kind(name: str) -> str:
    """Member type from the Hungarian prefix of a PO template member (mn, jd, sz, c)."""
    for p, k in (("mn", "Math Numeric"), ("jd", "Date"), ("sz", "String"), ("c", "Character")):
        if name.startswith(p) and name[len(p):len(p) + 1].isupper():
            return k
    return "Other"


def decode_podata(text: str, members: list[dict]) -> dict[int, str]:
    """{item id: stored value} of a PODATA text; the item ids come from the text, else from the template."""
    if not text:
        return {}
    parts = text.split("\0")
    meta = parts[1].split("|") if len(parts) > 1 else []
    try:
        ids = [int(x) for x in meta[2:]] if len(meta) > 2 else [m["item"] for m in members]
    except ValueError:
        ids = [m["item"] for m in members]
    return dict(zip(ids, parts[0].split("|")))


def po_values(members: list[dict], stored: dict[int, str]) -> list[dict]:
    out = []
    for m in sorted(members, key=lambda x: x["item"]):
        raw = stored.get(m["item"], "")
        value = raw.strip() if m.get("type") != "Math Numeric" else (raw.strip() or "0")
        if m.get("type") == "Date" and re.fullmatch(r"\d{8}", value):
            value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
        out.append({"item": m["item"], "name": m["name"], "alias": m.get("alias", ""), "type": m.get("type", ""),
                    "value": value})
    return out


# -- data selection -----------------------------------------------------------------------------------------------
COMP = {None: "=", "": "=", "NOT_EQ": "!=", "GR": ">", "LE": "<", "LE_OR_EQ": "<=", "GR_OR_EQ": ">=",
        "IN_LIST": "in", "NOT_IN_LIST": "not in", "EQ_OR_EMPTY": "= or blank", "IN_A_RANGE": "between",
        "NOT_IN_A_RANGE": "not between"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _operand(el) -> str:
    """Readable text of a zSubject / zPredicate operand."""
    for c in el.iter():
        tag = _local(c.tag)
        if tag in ("DSOBJBSTableColumn", "DSOBJTableColumn"):
            ref = next((x for x in c.iter() if _local(x.tag) == "Dbref"), None)
            if ref is not None:
                return f"BC {ref.get('szTable', '')}.{ref.get('szDict', '')}".strip()
        if tag in ("DSOBJLiteral", "DSOBJLiteralList", "DSOBJLiteralRange"):
            values = [(x.text or "").strip() or " " for x in c.iter()
                      if _local(x.tag).startswith("Literal") and x.text is not None and x.text.strip("\n\t")]
            sep = " - " if tag == "DSOBJLiteralRange" else ", "
            return sep.join(f'"{v}"' for v in values) or '""'
        if tag == "DSOBJMember":
            return f"PO {c.get('szTmplName', '')} item {c.get('idItem', '')}"
        if tag == "DSOBJReportVariable":
            return f"RV section {c.get('idSection', '')} variable {c.get('idVariable', '')}"
        if tag == "DSOBJSpecialValue":
            return {"6": "<Null Date>"}.get(c.get("nType", ""), f"<special {c.get('nType', '')}>")
        if tag == "DSOBJSystemValue":
            return f"SV {c.get('szName', '') or c.get('nType', '')}".strip()
    return "?"


def selection_text(xml: bytes) -> list[str] | None:
    """The criteria of an RDASelect record as lines 'BC T.DD op value [And|Or]'; [] for an empty selection,
    None when the XML cannot be read."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    nodes = [n for n in root.iter() if _local(n.tag) == "CRE_NODE"]
    lines = []
    for k, n in enumerate(nodes):
        subject = _children(n, "zSubject")
        predicate = _children(n, "zPredicate")
        text = (f"{_operand(subject[0]) if subject else '?'} {COMP.get(n.get('eCompType'), n.get('eCompType'))} "
                f"{_operand(predicate[0]) if predicate else '?'}")
        if k < len(nodes) - 1:
            text += " Or" if (n.get("logicOp") or "").upper() == "OR" else " And"
        lines.append(text)
    return lines


def section_of(record: dict) -> str:
    """The section id of an RDASelect record row (F98761 GNCID1)."""
    return str(record.get("GNCID1", "")).strip()


# -- print queue --------------------------------------------------------------------------------------------------
def print_queue_files(queue: str, report: str = "", version: str = "") -> list[dict]:
    """Output files in the print queue: name, report, version, run (local run stamp or server job), size, time."""
    if not queue or not os.path.isdir(queue):
        return []
    out = []
    for name in os.listdir(queue):
        if not name.lower().endswith(OUTPUT_EXT):
            continue
        m = LOCAL_RUN.match(name) or SERVER_FILE.match(name)
        if not m:
            continue
        rpt, ver = m.group(1).upper(), m.group(2).upper()
        if (report and rpt != report.upper()) or (version and ver != version.upper()):
            continue
        path = os.path.join(queue, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        run = f"{rpt}_{ver}_{m.group(3)}" if LOCAL_RUN.match(name) else m.group(3)
        out.append({"file": name, "report": rpt, "version": ver, "run": run, "size": st.st_size,
                    "modified": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "_mtime": st.st_mtime})
    out.sort(key=lambda r: r["_mtime"], reverse=True)
    return out


def runs(files: list[dict]) -> list[dict]:
    """Print queue files grouped by run, newest first."""
    grouped: dict[str, dict] = {}
    for f in files:
        g = grouped.setdefault(f["run"], {"job": f["run"], "report": f["report"], "version": f["version"],
                                          "modified": f["modified"], "files": []})
        g["files"].append({"file": f["file"], "size": f["size"]})
        g["modified"] = max(g["modified"], f["modified"])
    return sorted(grouped.values(), key=lambda g: g["modified"], reverse=True)


def safe_name(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.\-]{1,120}", name or "")) and ".." not in name
