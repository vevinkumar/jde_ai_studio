"""Versions: batch version overrides of a report ("ube_version") and processing option values of a batch or an
interactive version ("appl_version").

The result is a version specs zip (BuildResult.par), installed into an existing version with the runner tool
jde_omw_version_specs:
  RDASPEC/<R>.<V>.7.<section>.0.0.0.xml     RDASelect: data selection of a section (version override)
  RDASPEC/<R>.<V>.6.<section>.<n>.0.0.xml   RDASort: sequencing of a section (n = 1 header, then one per key)
  PODATA/<OBJ>.<V>.json                     processing option values (see po_values)
The version itself is created first (jde_omw_version_create, from an existing version); the template version
(+) keeps its own records, a section without overrides uses the template's.

PODATA, the F983051 processing option blob, is UTF-16 text "<v1>|<v2>|...\\0<format>|<template>|<id1>|<id2>|...
\\0\\0": one value per template member in item order (blank String / Character / Date " ", blank Math Numeric
"0", Date YYYYMMDD), format "1".
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .. import api
from .. import datatypes as T
from .. import er
from .. import lookup
from ..errors import BuildError
from ..par import NS_ATTRS, XML_DECL, Entry, clock, local, stamp_from, zip_bytes
from . import common

VERSION_RE = re.compile(r"[0-9A-Z]{1,10}")
SORT_OPTS = {"break", "A", "D"}

PO_HELP = """
Processing option values:
  "po_template"   the version's processing option template T... (default: the template named in source_par_b64)
  "po"            {"<member name or item number>": "value"}; members not listed keep their stored values when
                  installed. String / Character values up to the member length, Math Numeric numbers, Date
                  values as YYYYMMDD, YYYY-MM-DD or MM/DD/YYYY (stored as YYYYMMDD); "|" is not allowed
"""

UBE_HELP = """Kind "ube_version": overrides of a batch version (OMW type UBEVER, object "R55DEMO1|VER0001"): data
selection and sequencing per section, and processing option values. The result is a version specs zip for
jde_omw_version_specs; create the version first with jde_omw_version_create (from an existing version).

Definition:
  "report"        R55DEMO1
  "version"       up to 10 letters / digits, e.g. VER0001 (XJDE* / ZJDE* versions are not changed)
  "from"          the version it is created from (VERSION or OBJECT|VERSION; for the summary)
  "description"   version description (for the summary)
  "source_par_b64" optional: the report's PAR; sections and their views are checked against it
  "sections"      [{"id": 1, "view": "V55DEMO1",
                    "data_selection": "BC F55DEMO1.CO = \\"00001\\" Or BC F55DEMO1.CO = \\"00002\\"",
                    "sort": [["F55DEMO1", "CO", "break", "D"], "F55DEMO1.MCU"]}]
                  data_selection: BC <table>.<dd> <op> <literal / <Blank> / <Null> / <Null Date>> joined with And /
                  Or (op = != < > <= >=); "" = no data selection (all rows). The view defaults to the section's
                  view in source_par_b64.
                  sort: keys in order, each [table, dd, options...] or "TABLE.DD" or
                  {"column": "TABLE.DD", "order": "D", "level_break": true}; options "break" (level break),
                  "A" / "D" (ascending / descending)
""" + PO_HELP + """
Example:
  {"report": "R55DEMO1", "version": "VER0001", "from": "XJDE0001", "description": "Company 00001 only",
   "sections": [{"id": 1, "view": "V55DEMO1", "data_selection": "BC F55DEMO1.CO = \\"00001\\"",
                 "sort": [["F55DEMO1", "MCU", "break"]]}],
   "po_template": "T55DEMO1", "po": {"szDefaultCompany_CO": "00001"}}
"""

APPL_HELP = """Kind "appl_version": processing option values of an interactive version (OMW type APPLVER, object
"P55DEMO1|VER0001"). The result is a version specs zip for jde_omw_version_specs; create the version first with
jde_omw_version_create (from an existing version, with the po_template).

Definition:
  "application"   P55DEMO1
  "version"       up to 10 letters / digits, e.g. VER0001 (XJDE* / ZJDE* versions are not changed)
  "from"          the version it is created from (VERSION or OBJECT|VERSION; for the summary)
  "description"   version description (for the summary)
  "source_par_b64" optional: the application's PAR (gives the processing option template)
""" + PO_HELP + """
Example:
  {"application": "P55DEMO1", "version": "VER0001", "from": "ZJDE0001", "po_template": "T55DEMO1",
   "description": "Default company 00002", "po": {"szDefaultCompany_CO": "00002", "jdAsOfDate_UPMJ": "2026-12-31"}}
"""


# --- names ---------------------------------------------------------------------------------------------------------
def _names(defn: dict, key: str, kind: str, example: str) -> tuple[str, str]:
    obj = lookup.check_name(kind, defn.get(key) or defn.get("object"), example)
    ver = str(defn.get("version") or "").upper()
    if not VERSION_RE.fullmatch(ver):
        raise BuildError(f"version {defn.get('version')!r}: 1 to 10 letters or digits, e.g. VER0001")
    if ver.startswith(("XJDE", "ZJDE")):
        raise BuildError(f"version {ver}: XJDE* / ZJDE* versions are not changed; create a copy (e.g. VER0001)")
    return obj, ver


def _source(defn: dict, obj: str, ptype: str):
    if not defn.get("source_par_b64"):
        return None
    p = common.source_par(defn)
    if p.type != ptype or p.object != obj:
        raise BuildError(f"source_par_b64 is {p.type} {p.object}, not {ptype} {obj}")
    return p


def _from(defn: dict, obj: str) -> str:
    src = str(defn.get("from") or "").upper()
    if src and "|" not in src:
        src = f"{obj}|{src}"
    if src and not re.fullmatch(r"[PR][0-9A-Z]{1,9}\|[0-9A-Z]{1,10}", src):
        raise BuildError(f"from {defn.get('from')!r}: VERSION or OBJECT|VERSION")
    return src


# --- processing option values ----------------------------------------------------------------------------------------
def po_date(name: str, v: str) -> str:
    """Date value as stored: YYYYMMDD (blank " "); accepts YYYYMMDD, YYYY-MM-DD, MM/DD/YYYY."""
    v = v.strip()
    if not v:
        return " "
    for f in ("%Y%m%d", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(v, f).strftime("%Y%m%d")
        except ValueError:
            pass
    raise BuildError(f"po {name}: date expected (YYYYMMDD, YYYY-MM-DD or MM/DD/YYYY), got {v!r}")


def podata_text(template: str, ids: list[int], values: dict[int, str]) -> str:
    """The PODATA text of a version: values in item order, then format, template and item ids."""
    return "|".join(values[i] for i in ids) + "\0" + "|".join(["1", template] + [str(i) for i in ids]) + "\0\0"


def po_values(specs, template: str, given: dict) -> dict:
    """{"template", "items": [{"item", "name", "alias", "type", "value", "set"}], "podata"} for the given values
    (by member name or item number); members not given get the blank value."""
    template = lookup.check_name("po", template, "T55DEMO1")
    ds = lookup.ds_layout(specs, template)
    if not ds.members:
        raise BuildError(f"{template} has no members")
    by = {m["name"]: m for m in ds.members} | {str(m["item_id"]): m for m in ds.members}
    vals: dict[int, str] = {}
    for k, v in (given or {}).items():
        m = by.get(str(k))
        if m is None:
            raise BuildError(f"po: {template} has no member {k!r} (members: "
                             + ", ".join(f"{x['item_id']} {x['name']}" for x in ds.members) + ")")
        if m["item_id"] in vals:
            raise BuildError(f"po: {m['name']} given twice")
        v = "" if v is None else str(v)
        if "|" in v or "\0" in v:
            raise BuildError(f"po {m['name']}: '|' is not allowed in a value")
        typ = m["type"]
        if typ == T.MATH:
            v = v.strip() or "0"
            if not re.fullmatch(r"-?\d+(\.\d+)?", v):
                raise BuildError(f"po {m['name']}: number expected, got {v!r}")
        elif typ in (T.STRING, T.CHAR):
            limit = 1 if typ == T.CHAR else (m["length"] or None)
            if limit and len(v) > limit:
                raise BuildError(f"po {m['name']}: longer than {limit} characters")
            v = v or " "
        elif typ == T.DATE:
            v = po_date(m["name"], v)
        else:
            raise BuildError(f"po {m['name']}: {typ} values are not supported (String, Char, MathNumeric, JDEDate)")
        vals[m["item_id"]] = v
    ids = [m["item_id"] for m in ds.members]
    full = {m["item_id"]: vals.get(m["item_id"], "0" if m["type"] == T.MATH else " ") for m in ds.members}
    return {"template": template,
            "items": [{"item": m["item_id"], "name": m["name"], "alias": m["alias"], "type": m["type"],
                       "value": full[m["item_id"]], "set": m["item_id"] in vals} for m in ds.members],
            "podata": podata_text(template, ids, full)}


def _po_member(obj: str, ver: str, po: dict) -> tuple[str, bytes]:
    doc = {"object": obj, "version": ver, "template": po["template"], "format": "1",
           "items": po["items"], "podata": po["podata"]}
    return f"PODATA/{obj}.{ver}.json", json.dumps(doc, indent=1).encode("utf-8")


# --- batch versions ------------------------------------------------------------------------------------------------
def _sections(p) -> dict[int, str | None]:
    """{section id: view} of a report PAR."""
    out = {}
    for n, r in p.roots("RDASPEC").items():
        rec = r[0][0] if len(r) and len(r[0]) else r
        if local(rec.tag) == "RDASection":
            out[int(rec.get("SectionID"))] = rec.get("ViewName") or None
    return out


def _po_template(p, ptype: str) -> str | None:
    folder, tag, attr = ("RDASPEC", "RDAReport", "POTemplate") if ptype == "UBE" else \
        ("FDASPEC", "FDAApplication", "ProcessingOptionTemplate")
    for r in p.roots(folder).values():
        for el in r.iter():
            if local(el.tag) == tag and el.get(attr):
                return el.get(attr)
    return None


def _sort_keys(s: dict, sid: int) -> list[tuple[str, str, str, bool]]:
    keys = []
    for k in s.get("sort") or []:
        if isinstance(k, str):
            parts, opts = k.split("."), []
        elif isinstance(k, list) and len(k) >= 2 and all(isinstance(x, str) for x in k):
            parts, opts = k[:2], k[2:]
        elif isinstance(k, dict) and isinstance(k.get("column"), str):
            parts = k["column"].split(".")
            opts = (["D"] if str(k.get("order", "A")).upper().startswith("D") else []) + \
                (["break"] if k.get("level_break") else [])
        else:
            raise BuildError(f"section {sid} sort: {k!r} - use [table, dd, options...], \"TABLE.DD\" or "
                             '{"column": "TABLE.DD", "order": "D", "level_break": true}')
        if len(parts) != 2:
            raise BuildError(f"section {sid} sort: {k!r} - column as TABLE.DD")
        bad = set(opts) - SORT_OPTS
        if bad:
            raise BuildError(f"section {sid} sort {'.'.join(parts)}: unknown options {sorted(bad)} (break, A, D)")
        keys.append((parts[0].upper(), parts[1].upper(), "D" if "D" in opts else "A", "break" in opts))
    return keys


def _column(specs, table: str, dd: str, where: str) -> str:
    lay = lookup.table_layout(specs, table)
    if dd not in lay.cols:
        raise BuildError(f"{where}: {table} has no column {dd}")
    return lay.cols[dd][1]


def batch_specs(defn: dict, specs, rpt: str, ver: str, sections: dict | None, now) -> tuple[dict, list]:
    """({RDASPEC name: xml}, warnings) of the section overrides."""
    files, warnings = {}, []

    def spec(key: str, body: str) -> None:
        files[f"RDASPEC/{rpt}.{ver}.{key}.xml"] = (f'{XML_DECL}<RDASPEC Report="{rpt}" Version="{ver}" {NS_ATTRS}>'
                                                   f"<RDARecord>{body}</RDARecord></RDASPEC>")
    seen = set()
    for s in defn.get("sections") or []:
        if not isinstance(s, dict) or "id" not in s:
            raise BuildError("every section needs its id (the report's section number)")
        try:
            sid = int(s["id"])
        except (TypeError, ValueError):
            raise BuildError(f"section id {s['id']!r} must be a number") from None
        if sid in seen:
            raise BuildError(f"section {sid} given twice")
        seen.add(sid)
        if sections is not None and sid not in sections:
            raise BuildError(f"{rpt} has no section {sid} (sections: {', '.join(map(str, sorted(sections)))})")
        view = str(s.get("view") or (sections or {}).get(sid) or "").upper() or None
        if "data_selection" not in s and "sort" not in s:
            raise BuildError(f"section {sid}: give data_selection and / or sort")
        vcols = None
        if view:
            try:
                vcols = lookup.view_columns(specs, view)
            except BuildError:
                warnings.append(f"section {sid}: no layout of {view} - columns are checked against their tables")
        if "data_selection" in s:
            sel = s["data_selection"]
            if isinstance(sel, list):
                sel = " ".join(str(x).strip() for x in sel)
            sel = str(sel or "").strip()
            if not sel:
                spec(f"7.{sid}.0.0.0", f'<RDASelect SelectionFlag="false" SectionID="{sid}"><CRE_HEADER/></RDASelect>')
            else:
                if not view:
                    raise BuildError(f"section {sid}: data_selection needs the section's business view (view)")
                bc = {}
                for t, dd in re.findall(r"BC (\w+)\.(\w+)", sel):
                    t, dd = t.upper(), dd.upper()
                    bc[(t, dd)] = _column(specs, t, dd, f"section {sid} data_selection")
                    if vcols is not None and (t, dd) not in vcols:
                        raise BuildError(f"section {sid} data_selection: {t}.{dd} is not a column of {view}")
                for m in re.finditer(rf"({er.ER_OPERAND})\s*(?:!=|<=|>=|=|<|>)\s*({er.ER_OPERAND})", sel):
                    if not m.group(1).startswith("BC ") or m.group(2).startswith(
                            ("VA ", "BC ", "RV ", "SV ", "CO ", "PO ", "RI ")):
                        raise BuildError(f"section {sid} data_selection: each condition is BC <column> <op> "
                                         f"<literal / <Blank> / <Null>> ({m.group(0)})")
                ctx = er.new_context(specs, sid=sid, view=view, bc=bc, warnings=warnings, now=now)
                body, _ = er.criteria(sel, ctx, f"section {sid} data_selection")
                spec(f"7.{sid}.0.0.0", f'<RDASelect SectionID="{sid}">{er.cre_header(view, body, now)}</RDASelect>')
        if "sort" in s:
            keys = _sort_keys(s, sid)
            spec(f"6.{sid}.1.0.0", f'<RDASort SectionID="{sid}" ObjectID="1"/>')
            for n, (table, dd, order, brk) in enumerate(keys, start=2):
                _column(specs, table, dd, f"section {sid} sort")
                if vcols is not None and (table, dd) not in vcols:
                    raise BuildError(f"section {sid} sort: {table}.{dd} is not a column of {view}")
                lb = ' PropertyFlags="1"' if brk else ""
                spec(f"6.{sid}.{n}.0.0", f'<RDASort SectionID="{sid}" ObjectID="{n}" SortOrder="{order}" '
                                         f'ParentObjectID="1"{lb}><et:Dbref szTable="{table}" szDict="{dd}"/></RDASort>')
    return files, warnings


def _spec_key(n: str) -> tuple:
    f = n.rsplit("/", 1)[-1][:-4].split(".")
    return tuple(int(x) for x in f[2:] if x.isdigit())


def _result(kind: str, obj: str, ver: str, otype: str, members: list[tuple[str, bytes]], defn: dict,
            summary: list, warnings: list) -> api.BuildResult:
    st = stamp_from(defn)
    data = zip_bytes([Entry(n, b, st.zip_time) for n, b in members])
    src = _from(defn, obj)
    desc = str(defn.get("description") or "")
    if len(desc) > 50:
        raise BuildError("description max 50 characters")
    nxt = (f"first create the version: jde_omw_version_create(object={obj}, version={ver}"
           + (f", from_version={src}" if src else ", from_version=<an existing version>")
           + (f", description={desc!r}" if desc else "")
           + (f", po_template={defn['po_template']}" if otype == "APPLVER" and defn.get("po_template") else "")
           + "), then install these specs with jde_omw_version_specs")
    return api.BuildResult(kind, f"{obj}|{ver}", otype, data, summary=summary + [nxt], warnings=warnings)


@api.register("ube_version", "batch version overrides: report, version, sections [{id, view, data_selection, "
                             "sort}], po_template, po values", UBE_HELP)
def ube_version(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    rpt, ver = _names(defn, "report", "ube", "R55DEMO1")
    for k in ("application", "no_po"):
        if defn.get(k):
            raise BuildError(f"{k} is not valid for a batch version (kind appl_version is for applications)")
    p = _source(defn, rpt, "UBE")
    now = clock()
    files, warnings = batch_specs(defn, specs, rpt, ver, _sections(p) if p else None, now)
    members = [(n, x.encode("utf-8")) for n, x in files.items()]
    summary = []
    for n in files:
        k = _spec_key(n)
        summary.append(f"section {k[1]}: " + ("data selection" if k[0] == 7 else f"sequencing record {k[2]}"))
    template = defn.get("po_template") or (_po_template(p, "UBE") if p else None)
    if defn.get("po"):
        if not template:
            raise BuildError("po values need po_template (the report's processing option template)")
        po = po_values(specs, template, defn["po"])
        members.append(_po_member(rpt, ver, po))
        summary.append(f"processing options {po['template']}: "
                       + ", ".join(f"{i['name']}={i['value']!r}" for i in po["items"] if i["set"]))
    if not members:
        raise BuildError("nothing to install: give sections and / or po values")
    return _result("ube_version", rpt, ver, "UBEVER", members, defn, summary, warnings)


@api.register("appl_version", "interactive version processing option values: application, version, from, "
                              "po_template, po", APPL_HELP)
def appl_version(defn: dict, specs) -> api.BuildResult:
    app, ver = _names(defn, "application", "appl", "P55DEMO1")
    for k in ("report", "sections"):
        if defn.get(k):
            raise BuildError(f"{k} is not valid for an interactive version (kind ube_version is for reports)")
    p = _source(defn, app, "APPL")
    template = defn.get("po_template") or (_po_template(p, "APPL") if p else None)
    if not template:
        raise BuildError("po_template is required (the application's processing option template)")
    defn = dict(defn, po_template=template)
    po = po_values(specs, template, defn.get("po") or {})
    summary = [f"processing options {po['template']}: "
               + (", ".join(f"{i['name']}={i['value']!r}" for i in po["items"] if i["set"]) or "all blank")]
    return _result("appl_version", app, ver, "APPLVER", [_po_member(app, ver, po)], defn, summary, [])
