"""OMW project naming convention: which project an object goes to.

The objects of one change are split over up to four projects by whether they need a package build, so the
no-build projects can be promoted without waiting for a package:

  <BASE>_<NN>    build      APPL, UBE, UBEVER, TBLE, BSFN, BSVW, DSTR, GT, DD
  <BASE>_<NN>N   no build   APPLVER (interactive versions), UDC, RPDF / XMLP (report definitions, templates), SVCT
  <BASE>_<NN>V   no build   menus and tasks (MENU, SE_*, ACT_*)
  <BASE>_<NN>U   no build   user defined objects (ORCH, SREQ, RULE, QUERY, ...)

e.g. base PRJ100, sequence 01: PRJ100_01, PRJ100_01N, PRJ100_01V, PRJ100_01U. A project name is at most 30
characters (F98220 OMWPRJID).
"""
from __future__ import annotations

import re

MAX_LEN = 30
NAME_RE = re.compile(r"(?P<base>[A-Z0-9][A-Z0-9_]*?)_(?P<seq>\d{2})(?P<kind>[NVU]?)")
KINDS = {
    "": ("build", "needs a package build"),
    "N": ("no build", "interactive versions, UDCs, report definitions / XMLP templates, BSSV properties"),
    "V": ("no build", "menus / tasks"),
    "U": ("no build", "UDOs"),
}
TYPES = {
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
LIVE_PACKAGE = ("APPL", "UBE", "UBEVER", "BSVW", "DSTR")   # can go into a live package (Release 24 / Tools 9.2.8+)


def parse(project: str) -> dict | None:
    """{"base", "seq", "kind"} of a convention project name, else None."""
    p = (project or "").strip().upper()
    m = NAME_RE.fullmatch(p)
    return m.groupdict() if m and len(p) <= MAX_LEN else None


def kind_of(otype: str) -> str | None:
    """Project kind ('' build, N, V, U) of an OMW object type; None when the convention does not list it."""
    return KIND_OF.get((otype or "").strip().upper())


def version_type(obj: str) -> str:
    """OMW type of a version of an object: APPLVER for applications (P...), else UBEVER."""
    return "APPLVER" if (obj or "").strip().upper().startswith("P") else "UBEVER"


def project_name(base: str, seq, kind: str) -> str:
    name = f"{base.strip().upper()}_{int(seq):02d}{kind}"
    p = parse(name)
    if not p or p["kind"] != kind:
        raise ValueError(f"{name!r} is not a valid project name (base [A-Z0-9_], max {MAX_LEN} characters)")
    return name


def projects(base: str, seq="01") -> dict[str, str]:
    return {k: project_name(base, seq, k) for k in KINDS}


def check(project: str, otype: str) -> tuple[bool, str]:
    """(ok, message) for adding an object of otype to project. Projects outside the convention and types the
    convention does not list pass with a note."""
    p, t = parse(project), (otype or "").strip().upper()
    if p is None:
        return True, f"{project} does not follow the <BASE>_<NN>[N|V|U] naming convention (not checked)"
    k = kind_of(t)
    if k is None:
        return True, f"object type {t} is not covered by the naming convention (not checked)"
    if k == p["kind"]:
        return True, ""
    want = project_name(p["base"], p["seq"], k)
    return False, (f"{t} objects belong in {want} ({KINDS[k][0]}: {KINDS[k][1]}), not in {project.upper()} "
                   f"({KINDS[p['kind']][0]}: {KINDS[p['kind']][1]})")


def plan(base: str, seq="01", types: list[str] | tuple = ()) -> dict:
    """The four project names and, per object type, the project it belongs in."""
    out = {"projects": projects(base, seq), "objects": {}}
    for t in types:
        k = kind_of(t)
        out["objects"][t.upper()] = None if k is None else project_name(base, seq, k)
    return out


def next_sequence(base: str, existing: list[str]) -> str:
    """The next free two-digit sequence of a base, given existing project names."""
    used = [int(p["seq"]) for p in (parse(e) for e in existing) if p and p["base"] == base.strip().upper()]
    return f"{max(used, default=0) + 1:02d}"
