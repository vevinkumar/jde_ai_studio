"""OMW project naming convention: which project an object goes to.

The objects of one change are split over up to four projects by whether they need a package build, so the
no-build projects can be promoted without waiting for a package:

  <BASE>_<NN>    build      APPL, UBE, UBEVER, TBLE, BSFN, BSVW, DSTR, GT, DD
  <BASE>_<NN>N   no build   interactive versions (APPLVER), UDC, report definitions / XMLP templates, BSSV properties
  <BASE>_<NN>V   no build   menus and tasks (Solution Explorer)
  <BASE>_<NN>U   no build   UDOs (orchestrations, service requests, rules, queries, pages, ...)

Example: base PRJ100, sequence 01 gives PRJ100_01, PRJ100_01N, PRJ100_01V and PRJ100_01U.
"""
from __future__ import annotations

import re

MAX_LEN = 30                        # F98220.OMWPRJID
NAME_RE = re.compile(r"(?P<base>[A-Z0-9][A-Z0-9_]*?)_(?P<seq>\d{2})(?P<kind>[NVU]?)")
BASE_RE = re.compile(r"[A-Z0-9][A-Z0-9_]{1,25}")
KINDS = {
    "": ("build", "needs a package build"),
    "N": ("no build", "interactive versions, UDCs, report definitions / XMLP templates, BSSV properties"),
    "V": ("no build", "menus / tasks"),
    "U": ("no build", "UDOs"),
}
TYPES = {                           # OMW object types (UDC H92/OT; UDO types H92/WT)
    "": ("APPL", "UBE", "UBEVER", "TBLE", "BSFN", "BSVW", "DSTR", "GT", "DD"),
    "N": ("APPLVER", "UDC", "RPDF", "XMLP", "SVCT"),
    "V": ("MENU", "SE_TASK", "SE_REL", "SE_RULE", "SE_VAR", "ACT_TASK", "ACT_REL", "ACT_RULE", "ACT_VAR",
          "ACT_DOC"),
    "U": ("CAFE1", "COMPOSITE", "E1PAGE", "FORMAT", "FORMEXTNS", "IMAGE", "LEX", "NTF", "ONEVIEW", "ORCH",
          "PERSFORM", "PROCESS", "QUERY", "RULE", "SCHEDULE", "SEARCH", "SREQ", "WATCHLIST", "WIDGET", "WLST",
          "XREF"),
}
KIND_OF = {t: k for k, ts in TYPES.items() for t in ts}
UDO_TYPES = TYPES["U"]


def parse(project: str) -> dict | None:
    """{'base', 'seq', 'kind'} of a project name that follows the convention, else None."""
    p = (project or "").strip().upper()
    m = NAME_RE.fullmatch(p)
    return m.groupdict() if m and len(p) <= MAX_LEN else None


def kind_of(otype: str) -> str | None:
    """Project kind ('' build, N, V, U) of an OMW object type; None when the convention does not list it."""
    return KIND_OF.get((otype or "").strip().upper())


def project_name(base: str, seq, kind: str) -> str:
    name = f"{base.strip().upper()}_{int(seq):02d}{kind}"
    parsed = parse(name)
    if not parsed or parsed["kind"] != kind:
        raise ValueError(f"{name!r} is not a valid project name (base [A-Z0-9_], at most {MAX_LEN} characters)")
    return name


def projects(base: str, seq="01") -> dict:
    """The four project names of a base and sequence, keyed build / N / V / U."""
    return {k or "build": project_name(base, seq, k) for k in KINDS}


def check(project: str, otype: str) -> tuple[bool, str]:
    """(ok, message) for putting an object of type otype into project. Types the convention does not list
    pass with a note; a project name outside the convention is refused."""
    p, t = parse(project), (otype or "").strip().upper()
    if p is None:
        return False, (f"{(project or '').strip().upper()} does not follow the project naming convention "
                       "<BASE>_<NN>[N|V|U] (e.g. PRJ100_01, PRJ100_01N, PRJ100_01V, PRJ100_01U)")
    k = kind_of(t)
    if k is None:
        return True, f"object type {t} is not covered by the naming convention (not checked)"
    if k == p["kind"]:
        return True, ""
    want = project_name(p["base"], p["seq"], k)
    return False, (f"{t} objects belong in {want} ({KINDS[k][0]}: {KINDS[k][1]}), not in {project.strip().upper()} "
                   f"({KINDS[p['kind']][0]}: {KINDS[p['kind']][1]})")


def next_projects(base: str, existing) -> dict:
    """The next free sequence of base, given existing project names: {'sequence', 'projects'}."""
    b = (base or "").strip().upper()
    seqs = [int(p["seq"]) for p in (parse(e) for e in existing) if p and p["base"] == b]
    seq = (max(seqs) + 1) if seqs else 1
    if seq > 99:
        raise ValueError(f"base {b} has used every sequence 01-99")
    return {"sequence": f"{seq:02d}", "projects": projects(b, seq)}


def plan(base: str, seq, types) -> dict:
    """The project names and the project per object type."""
    out = {"projects": projects(base, seq), "objects": {}}
    for t in types:
        k = kind_of(t)
        out["objects"][t.upper()] = None if k is None else project_name(base, seq, k)
    return out
