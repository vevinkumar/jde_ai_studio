"""Offline checks of a PAR before it is restored with OMW.

Reports (UBE) get the full check; other types (APPL, TBLE, BSVW, DSTR, GT, BSFN / NER) get the structural checks:
manifest / F9860 / F9861 name, spec XML parses, GBRSPEC zip comment = record count, links resolve, If / While
nesting.

validate(par, specs, ref=None) -> {"ok", "summary", "errors": [...], "warnings": [...], "info": [...]}; each finding
is {"code", "where", "message"}.
  errors    break the restore or the report design tool (missing zip comment count, event rule comment over 80
            characters, links to missing specs / sections, duplicate ids, id counters below used ids, unbalanced
            If / While, Table I/O or business function parameters the table / data structure does not have)
  warnings  differ from what the design tools write, or operands that resolve to nothing
  info      facts worth knowing (layouts not available, id gaps)
ref = the PAR a clone or patch was made from: a clone that shares event rule keys with it is an error.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from . import lookup
from .errors import BuildError, ParError
from .par import ET_NS, NS, Par, get_col, local, read

COMMENT_MAX = 80
REQUIRED = ("manifest.xml", "F9860.xml", "F9861.xml", "specs.zip")
UBE_DIRS = {"RDASPEC", "RDATEXT", "GBRLINK", "GBRSPEC", "DSTMPL"}
REC_TAGS = {"1": "RDAReport", "2": "RDASection", "3": "RDAObject", "5": "RDAJoin", "6": "RDASort", "7": "RDASelect",
            "8": "RDADest", "9": "RDAMap"}
SCOPES = {"4": "report", "8": "section", "32": "event"}
REPORT_EVENT_NAMES = {"11": "Initialize Section", "13": "Do Section", "12": "Advance Section", "15": "End Section",
                      "65535": "Variables"}


class Findings:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, str, str]] = []
        self.summary = ""

    def fail(self, code, where, msg):
        self.items.append(("error", code, where, msg))

    def warn(self, code, where, msg):
        self.items.append(("warning", code, where, msg))

    def info(self, code, where, msg):
        self.items.append(("info", code, where, msg))

    def result(self) -> dict:
        out = {"ok": not any(lv == "error" for lv, *_ in self.items), "summary": self.summary,
               "errors": [], "warnings": [], "info": []}
        key = {"error": "errors", "warning": "warnings", "info": "info"}
        for lv, code, where, msg in self.items:
            out[key[lv]].append({"code": code, "where": where, "message": msg})
        return out


def _int(v):
    return int(v) if v is not None and re.fullmatch(r"-?\d+", str(v)) else None


def _expr_hint(root, el) -> str:
    for h in root.iter(f"{NS}DSOBJExpressionHeader"):
        if any(x is el for x in h.iter()):
            return f' in expression "{h.get("text")}"'
    return ""


def validate(par: bytes, specs=None, ref: bytes | None = None) -> dict:
    f = Findings()
    try:
        p = read(par)
    except ParError as e:
        f.fail("zip", "par", str(e))
        return f.result()
    missing = [m for m in REQUIRED if m not in p.members]
    for m in missing:
        f.fail("members", m, "missing from the PAR")
    if missing:
        return f.result()
    if not p.members["manifest.xml"].startswith(b"\xff\xfe"):
        f.fail("manifest", "manifest.xml", "not UTF-16LE with BOM (OMW writes UTF-16)")
    if not p.object:
        f.fail("manifest", "manifest.xml", "no omwObject id / type")
        return f.result()
    for member in ("F9860.xml", "F9861.xml"):
        got = get_col(p.text(member), "SIOBNM")
        if got != p.object:
            f.fail("name", member, f"SIOBNM '{got}' differs from manifest id '{p.object}'")
    refp = None
    if ref is not None:
        try:
            refp = read(ref)
        except ParError as e:
            f.info("clone", "ref", f"reference PAR not readable: {e}")
    if p.type == "UBE":
        _validate_ube(p, f, specs, refp)
    else:
        _validate_generic(p, f, refp)
    return f.result()


def _roots(p: Par, f: Findings, dirs: set | None) -> tuple[dict, dict]:
    roots, comments = {}, {}
    for n, data in p.specs.items():
        comments[n] = p.spec_info[n][1]
        if dirs and n.split("/")[0] not in dirs:
            f.warn("members", n, "unknown folder in specs.zip")
        if not n.lower().endswith(".xml"):
            continue
        try:
            roots[n] = ET.fromstring(data)
        except ET.ParseError as e:
            f.fail("xml", n, f"does not parse: {e}")
    return roots, comments


def _nesting(root, where_of, f: Findings, strict_comment: bool) -> None:
    stack = []
    for i, st in enumerate(root, 1):
        t, at = local(st.tag), where_of(i)
        if t == "GBRCOMMENT":
            txt = st.findtext(f"{NS}text") or ""
            if len(txt) > COMMENT_MAX:
                (f.fail if strict_comment else f.warn)(
                    "er-comment", at, f"comment is {len(txt)} characters (limit {COMMENT_MAX}; a longer one makes "
                                      f"the report open blank in the design tool): {txt[:40]}...")
        elif t == "GBRCRIT":
            stack.append("While" if st.get("type") == "WHILE" else "If")
        elif t == "GBRElse":
            if not stack or stack[-1] != "If":
                f.fail("er-nesting", at, "Else without an open If")
        elif t in ("GBREndIf", "GBREndWhile"):
            want = "If" if t == "GBREndIf" else "While"
            if not stack or stack[-1] != want:
                f.fail("er-nesting", at, f"End {want} without an open {want}")
            else:
                stack.pop()
    if stack:
        f.fail("er-nesting", where_of(0).split(" #")[0], f"{len(stack)} If/While without End ({', '.join(stack)})")


def _clone_check(p: Par, specs: dict, f: Findings, refp: Par | None) -> None:
    if refp is None:
        return
    ref_guids = {PurePosixPath(x).stem for x in refp.specs if x.startswith("GBRSPEC/")}
    shared = sorted(set(specs) & ref_guids)
    if refp.object != p.object and shared:
        f.fail("clone", "ref", f"{len(shared)} event rule keys shared with {refp.object}: restoring would overwrite "
                               f"{refp.object}'s event rules (e.g. {shared[0]})")
    elif refp.object == p.object:
        f.info("clone", "ref", f"same object {p.object}: {len(shared)} of {len(specs)} event rule keys kept (patch)")


def _validate_generic(p: Par, f: Findings, refp: Par | None) -> None:
    roots, comments = _roots(p, f, None)
    specs = {PurePosixPath(n).stem: (n, r) for n, r in roots.items() if n.startswith("GBRSPEC/")}
    link_keys = {r.get("EventSpecKey") for n, r in roots.items() if n.startswith("GBRLINK/")}
    for n, r in roots.items():
        if n.startswith("GBRLINK/") and r.get("EventSpecKey") and r.get("EventSpecKey") not in specs:
            f.fail("refs", n, f"EventSpecKey {r.get('EventSpecKey')} has no GBRSPEC/{r.get('EventSpecKey')}.xml")
        if n.startswith("GBRLINK/") and r.get("ApplicationID") not in (None, p.object):
            f.fail("name", n, f"ApplicationID '{r.get('ApplicationID')}' differs from '{p.object}'")
    ner_keys = set()
    if "F9862.xml" in p.members:
        ner_keys = {k for k in re.findall(r'<col name="SIEVSK">([^<]*)</col>', p.text("F9862.xml")) if k.strip()}
    for guid, (n, r) in specs.items():
        if guid not in link_keys and guid not in ner_keys:
            f.warn("events", n, "event rule spec not referenced by any link")
        if r.get("szEventSpecKey") not in (None, guid):
            f.fail("events", n, f"szEventSpecKey '{r.get('szEventSpecKey')}' differs from the file name")
        want = str(len(r)).encode()
        if not comments.get(n):
            if guid not in ner_keys:
                f.warn("zip-comment", n, f"no zip entry comment (the restore of report / application event rules "
                                         f"needs the record count {want.decode()})")
        elif comments[n] != want:
            f.fail("zip-comment", n, f"zip entry comment {comments[n]!r} differs from the record count "
                                     f"{want.decode()} (OMW: 'Illegal ER line count')")
        _nesting(r, lambda i, g=guid: f"{g} #{i}", f, False)
    if p.type == "APPL":
        _validate_appl(roots, specs, f, p.object)
    if p.type == "BSFN":
        for n, r in roots.items():
            if n.startswith("BUSFUNC/") and not r.get("szDsTmplName"):
                f.warn("bsfn", n, "business function without data structure")
    _clone_check(p, specs, f, refp)
    folders = Counter(n.split("/")[0] for n in roots)
    f.summary = f"{p.type} {p.object}: " + ", ".join(f"{k} {v}" for k, v in sorted(folders.items()))


def _validate_appl(roots: dict, specs: dict, f: Findings, oid: str) -> None:
    tmpl = next((el.get("ProcessingOptionTemplate") for n, r in roots.items() if n.startswith("FDASPEC/")
                 for el in r.iter(f"{NS}FDAApplication") if el.get("ProcessingOptionTemplate")), None)
    hdr = roots.get(f"SVRHDR/{oid}.xml")
    if tmpl and hdr is not None and hdr.get("ProcessingOptionTemplateName") != tmpl:
        uses = sum(1 for _, r in specs.values() for el in r.iter(f"{NS}DSOBJMember") if el.get("szTmplName") == tmpl)
        msg = (f"ASVRHeader ProcessingOptionTemplateName '{hdr.get('ProcessingOptionTemplateName') or ''}' differs "
               f"from FDAApplication ProcessingOptionTemplate '{tmpl}' (the design tool writes both)")
        if uses:
            f.fail("svrhdr", f"SVRHDR/{oid}.xml", f"{msg}: the {uses} PO operand(s) in the event rules fail "
                                                  "validation (invalid data structure or member)")
        else:
            f.warn("svrhdr", f"SVRHDR/{oid}.xml", msg)
    udc = sorted({n.split("/")[-1] for n, r in roots.items() if n.startswith("FDASPEC/")
                  for el in r.iter() if el.get("ControlType") == "UDCEDIT"})
    if udc:
        f.warn("udcedit", ", ".join(udc[:5]), "ControlType UDCEDIT is deprecated: use an edit control with the UDC "
                                             "visual assist")
    forms = {el.get("FormName") for n, r in roots.items() if n.startswith("FDASPEC/")
             for el in r.iter() if local(el.tag) in ("FDAForm", "FDASubForm")}
    for n, r in roots.items():
        if n.startswith("GBRLINK/") and forms and r.get("FormOrSectionID") not in forms:
            f.fail("name", n, f"links {r.get('ApplicationID')} {r.get('FormOrSectionID')}, not a form of {oid}")
        elif n.startswith(("FDASPEC/", "FDATEXT/", "SVR")) and r.get("ApplicationName") not in (None, oid):
            f.fail("name", n, f"ApplicationName '{r.get('ApplicationName')}' differs from '{oid}'")


def _validate_ube(p: Par, f: Findings, provider, refp: Par | None) -> None:
    rpt = p.object
    unexpected = set(p.members) - set(REQUIRED)
    if unexpected:
        f.warn("members", "par", f"unexpected members {sorted(unexpected)}")
    f9860 = p.text("F9860.xml")
    if len(get_col(f9860, "SIMD")) > 30:
        f.info("title", "F9860.xml", "SIMD longer than 30 characters: standard page headers truncate it")
    roots, comments = _roots(p, f, UBE_DIRS)

    def spec_files(folder):
        return [(n, r) for n, r in roots.items() if n.startswith(folder + "/")]

    report = None
    sections: dict = {}
    objects: dict = defaultdict(dict)
    sorts: dict = defaultdict(dict)
    selects: set = set()
    text_refs: dict = defaultdict(list)
    off_grid: list = []
    versions = set()
    for n, r in spec_files("RDASPEC"):
        fname = n.split("/")[-1]
        parts = fname[:-4].split(".")
        if r.get("Report") != rpt or not fname.startswith(f"{rpt}."):
            f.fail("name", n, f"Report '{r.get('Report')}' / file name differs from '{rpt}'")
        versions.add(r.get("Version"))
        rec = r.find(f"{NS}RDARecord")
        el = rec[0] if rec is not None and len(rec) else None
        if el is None or len(parts) < 7:
            f.fail("rdaspec", n, "no record or unexpected file name")
            continue
        rt, k = parts[2], parts[3:]
        tag = local(el.tag)
        if REC_TAGS.get(rt, tag) != tag:
            f.fail("rdaspec", n, f"record type {rt} holds <{tag}>")
            continue
        for attr, v in el.attrib.items():
            if attr.endswith("TextID") and attr != "NextTextID" and _int(v) is not None:
                text_refs[int(v)].append(n)
        for attr in ("LeftCoordinate", "TopCoordinate", "Width", "Height"):
            v = _int(el.get(attr))
            if v is not None and v % 15:
                off_grid.append(f"{fname} {attr}={v}")
        sid = _int(el.get("SectionID"))
        if tag == "RDAReport":
            report = el
        elif tag == "RDASection":
            if str(sid) != k[0]:
                f.fail("rdaspec", n, f"SectionID {sid} differs from file key {k[0]}")
            if sid in sections:
                f.fail("ids", n, f"duplicate SectionID {sid}")
            sections[sid] = el
            if el.get("ObjectID") != el.get("SectionID"):
                f.warn("ids", n, f"section ObjectID {el.get('ObjectID')} differs from SectionID {sid}")
        elif tag == "RDAObject":
            oid = _int(el.get("ObjectID"))
            if [str(sid), el.get("SequenceID"), el.get("ObjectSequence", "0")] != k[:3]:
                f.fail("rdaspec", n, "SectionID/SequenceID/ObjectSequence differ from the file key")
            if oid in objects[sid]:
                f.fail("ids", n, f"ObjectID {oid} also used by {objects[sid][oid][0].split('/')[-1]}")
            objects[sid][oid] = (n, el)
        elif tag == "RDASort":
            sorts[sid][_int(el.get("ObjectID"))] = el
            if [str(sid), el.get("ObjectID")] != k[:2]:
                f.fail("rdaspec", n, "SectionID/ObjectID differ from the file key")
        elif tag == "RDASelect":
            selects.add(sid)
    if report is None:
        f.fail("rdaspec", "RDASPEC", "no RDAReport record")
    po_tmpl = report.get("POTemplate") if report is not None else None
    if (po_tmpl or "") != get_col(f9860, "SIMID1"):
        f.warn("po", "F9860.xml", f"SIMID1 '{get_col(f9860, 'SIMID1')}' differs from RDAReport POTemplate "
                                  f"'{po_tmpl or ''}' (OMW writes the template to SIMID1)")
    not_checked: set = set()
    po_items = None
    if po_tmpl and provider is not None:
        try:
            po_items = {m["item_id"]: m["name"] for m in lookup.ds_layout(provider, po_tmpl).members}
        except BuildError:
            not_checked.add(po_tmpl)
    if len(versions) > 1:
        f.info("rdaspec", "RDASPEC", f"several versions in one PAR: {sorted(map(str, versions))}")

    for sid in sorted(set(objects) | set(sorts) | selects):
        if sid not in sections:
            f.fail("refs", f"S{sid}", "objects/sorts/selection for a section that does not exist")
    for sid, sec in sorted(sections.items()):
        where = f"S{sid}"
        nxt, ids = _int(sec.get("NextObjectID")), list(objects[sid])
        if ids and (nxt is None or nxt <= max(ids)):
            f.fail("ids", where, f"NextObjectID {nxt} is not above the highest ObjectID {max(ids)}: the design "
                                 "tool would give the next new object a used ID")
        elif ids and nxt != max(ids) + 1:
            f.info("ids", where, f"NextObjectID {nxt}, highest ObjectID {max(ids)} (gap)")
        if 1 not in sorts[sid]:
            f.warn("layout", where, "no sort placeholder record 6.<section>.1 (every section has one)")
        if sid not in selects:
            f.warn("layout", where, "no data selection record 7.<section> (every section has one)")
        parent = _int(sec.get("ParentSectionID"))
        tsec, tobj = _int(sec.get("TriggerSectionID")), _int(sec.get("TriggerObjectID"))
        if parent is not None and parent not in sections:
            f.fail("refs", where, f"ParentSectionID {parent} does not exist")
        if sec.get("TriggerSectionID") is not None and tsec is None:
            f.fail("refs", where, f"TriggerSectionID {sec.get('TriggerSectionID')!r} is not a number")
        if tsec is not None:
            if tsec not in sections:
                f.fail("refs", where, f"TriggerSectionID {tsec} does not exist")
            elif tobj not in objects[tsec]:
                f.fail("refs", where, f"TriggerObjectID {tobj} is not an object of S{tsec}")
            else:
                tel = objects[tsec][tobj][1]
                if tel.get("ObjectSequence", "0") != "0":
                    f.warn("refs", where, f"TriggerObjectID {tobj} is a column heading, not the field")
                d = tel.find(f"{ET_NS}Dbref")
                key = (d.get("szTable"), d.get("szDict")) if d is not None else None
                breaks = {(s.find(f"{ET_NS}Dbref").get("szTable"), s.find(f"{ET_NS}Dbref").get("szDict"))
                          for s in sorts[tsec].values()
                          if s.get("PropertyFlags") == "1" and s.find(f"{ET_NS}Dbref") is not None}
                if key not in breaks:
                    f.warn("layout", where, f"trigger column {key} is not a level-break sort key of S{tsec}")
        for oid, (n, el) in sorted(objects[sid].items()):
            ssec, sobj = _int(el.get("SourceSectionID")), _int(el.get("SourceObjectID"))
            if sobj is None:
                continue
            if ssec not in sections or sobj not in objects[ssec]:
                f.warn("refs", n, f"total source S{ssec} object {sobj} does not exist")
            elif objects[ssec][sobj][1].get("ObjectSequence", "0") != "0":
                f.warn("refs", n, f"total source S{ssec} object {sobj} is a column heading, not the field")

    texts: dict = {}
    for n, r in spec_files("RDATEXT"):
        tid = _int(r.get("TextID"))
        if r.get("Report") != rpt or n.split("/")[-1].split(".")[2] != str(tid):
            f.fail("name", n, "Report/TextID differ from the file name")
        texts[tid] = n
    if report is not None:
        nxt = _int(report.get("NextTextID"))
        used = set(text_refs) | set(texts)
        top = max(used) if used else 0
        if nxt is None or nxt < top:
            f.fail("ids", "RDAReport", f"NextTextID {nxt} is below the highest TextID used ({top}): the design tool "
                                      "would give the next new text a used ID")
        elif nxt != top:
            f.info("ids", "RDAReport", f"NextTextID {nxt}, highest TextID used {top}")
    for tid, users in sorted(text_refs.items()):
        if len(set(users)) > 1:
            f.warn("ids", f"TextID {tid}", "used by " + ", ".join(sorted(u.split("/")[-1] for u in set(users))))
    orphans = sorted(t for t in texts if t not in text_refs and t != 1)
    if orphans:
        f.info("texts", "RDATEXT", f"text records no object references: TextID {orphans}")
    if off_grid:
        f.info("layout", "RDASPEC", f"{len(off_grid)} coordinates not on the 15-twip grid, e.g. {off_grid[0]}")

    specs = {n.split("/")[-1][:-4]: (n, r) for n, r in spec_files("GBRSPEC")}
    links: dict = {}
    seen: dict = {}
    for n, r in spec_files("GBRLINK"):
        sec, ev, key = r.get("FormOrSectionID") or "", r.get("EventID") or "", r.get("EventSpecKey") or ""
        if r.get("ApplicationID") != rpt:
            f.fail("name", n, f"ApplicationID '{r.get('ApplicationID')}' differs from '{rpt}'")
        if n.split("/")[-1] != f"2.{rpt}.{r.get('VersionID')}.{sec}.0.{ev}.xml":
            f.warn("events", n, "file name differs from 2.<report>.<version>.<section>.0.<event>.xml")
        if sec and (not re.fullmatch(r"S\d+", sec) or int(sec[1:]) not in sections):
            f.fail("refs", n, f"event link for section {sec}, which does not exist")
        if (sec, ev) in seen:
            f.fail("events", n, f"second link for {sec or 'report'} event {ev} (also {seen[(sec, ev)]})")
        seen[(sec, ev)] = n
        if key not in specs:
            f.fail("refs", n, f"EventSpecKey {key} has no GBRSPEC/{key}.xml")
        elif key in links:
            f.fail("events", n, f"EventSpecKey {key} is linked twice")
        else:
            links[key] = (sec, ev)

    def label(guid):
        sec, ev = links.get(guid, ("?", "?"))
        return f"{sec or 'report'} {REPORT_EVENT_NAMES.get(ev, 'event ' + ev)}"

    for guid, (n, r) in specs.items():
        if guid not in links:
            f.warn("events", n, "event rule spec not referenced by any link")
        if r.get("szEventSpecKey") != guid:
            f.fail("events", n, f"szEventSpecKey '{r.get('szEventSpecKey')}' differs from the file name")
        want = str(len(r)).encode()
        if comments.get(n) != want:
            f.fail("zip-comment", f"{label(guid)} ({guid})",
                   f"zip entry comment {comments.get(n)!r} differs from the record count {want.decode()} "
                   "(OMW: 'Illegal ER line count')")

    decls: dict = {}
    decl_elems: set = set()
    for guid, (sec, ev) in links.items():
        for st in specs[guid][1]:
            if local(st.tag) != "GBRVAR":
                continue
            v = st.find(f"{NS}DSOBJVariable")
            if v is None:
                f.fail("vars", label(guid), f"variable {st.get('szVariableName')} without DSOBJVariable")
                continue
            decl_elems.add(id(v))
            ws = v.get("wStyle")
            scope = {"4": ("R",), "8": ("S", sec), "32": ("E", guid)}.get(ws)
            expected = {"4": not sec and ev == "65535", "8": bool(sec) and ev == "65535", "32": ev != "65535"}
            if scope is None or not expected[ws]:
                f.warn("vars", label(guid), f"{st.get('szVariableName')} wStyle {ws} declared in an unusual place")
                scope = scope or ("?", guid)
            k = (scope, v.get("idVariable"))
            if k in decls:
                f.fail("vars", label(guid), f"idVariable {v.get('idVariable')} declared twice "
                                            f"({decls[k][0]}, {st.get('szVariableName')})")
            decls[k] = (st.get("szVariableName") or "", v)

    iseq_diff: Counter = Counter()
    page_diff: Counter = Counter()
    for guid, (sec, ev) in links.items():
        n, root = specs[guid]
        where = label(guid)
        sid = int(sec[1:]) if sec else None
        view = sections[sid].get("ViewName") if sid in sections else None
        _nesting(root, lambda i, w=where: f"{w} #{i}", f, True)
        for i, st in enumerate(root, 1):
            t, at = local(st.tag), f"{where} #{i}"
            if t == "GBRFileIOOp":
                fio = st.find(f"{NS}DSOBJFileIO")
                if fio is None or fio.get("nType") != "Table":
                    continue
                table = fio.get("Name")
                lay = _table(provider, table)
                if lay is None:
                    not_checked.add(table)
                    continue
                index = _int(st.get("indexId"))
                keys = lay.indexes.get(index)
                if keys is None and not (index is None and st.get("operation") in ("SELECT_ALL", "CLOSE")):
                    f.fail("table-io", at, f"{table} has no index {index} (indexes {sorted(lay.indexes)})")
                for prm in st.findall(f"{NS}GBRParam"):
                    di = prm.find(f"{NS}DSItem")
                    tc = di.find(f"{NS}DsObjTo/{NS}DSOBJTableColumn") if di is not None else None
                    d = tc.find(f"{ET_NS}Dbref") if tc is not None else None
                    if d is None:
                        continue
                    dd = d.get("szDict")
                    if dd not in lay.cols:
                        f.fail("table-io", at, f"{table} has no column {dd}")
                        continue
                    off = st.get("disabled") == "true"
                    if _int(tc.get("iSeq")) != lay.cols[dd][0]:
                        iseq_diff[(table, off)] += 1
                    if di.get("copyWord") == "EQUAL" and keys is not None and dd not in keys:
                        f.fail("table-io", at, f"key {dd} is not in {table} index {index} ({', '.join(keys)})")
                    if keys is not None and _int(di.get("page")) != len(keys):
                        page_diff[(table, index, off)] += 1
            elif t == "GBRBF":
                tmpl = st.get("szTmplName") or ""
                ds = _ds(provider, tmpl)
                if ds is None:
                    not_checked.add(tmpl)
                    continue
                by_item = {m["item_id"]: m for m in ds.members}
                for prm in st.findall(f"{NS}ERPARAM"):
                    iid = _int(prm.get("idItem"))
                    if iid not in by_item:
                        f.fail("bsfn", at, f"{st.get('szFuncName')}: {tmpl} has no item {iid}")
                    elif prm.get("idType") != by_item[iid]["type"]:
                        f.warn("bsfn", at, f"{st.get('szFuncName')}: item {iid} ({by_item[iid]['name']}) idType "
                                           f"{prm.get('idType')} differs from {by_item[iid]['type']}")
        for el in root.iter():
            t = local(el.tag)
            if t == "DSOBJVariable" and id(el) not in decl_elems:
                ws = el.get("wStyle")
                scope = {"4": ("R",), "8": ("S", sec), "32": ("E", guid)}.get(ws, ("?",))
                d = decls.get((scope, el.get("idVariable")))
                other = None if d is not None else next(
                    ((k[0][0], v) for k, v in decls.items()
                     if k[1] == el.get("idVariable") and k[0][0] != "?"
                     and (v[1].get("szDict"), v[1].get("dataType")) == (el.get("szDict"), el.get("dataType"))), None)
                if other is not None:
                    f.info("vars", where, f"{SCOPES.get(ws, 'wStyle ' + str(ws))} variable #{el.get('idVariable')} "
                                          f"({el.get('szDict')}) is declared as {other[1][0]} in another scope"
                                          + _expr_hint(root, el))
                elif d is None:
                    f.warn("vars", where, f"{SCOPES.get(ws, 'wStyle ' + str(ws))} variable "
                                          f"#{el.get('idVariable')} ({el.get('szDict')}) is not declared"
                                          + _expr_hint(root, el))
                elif (d[1].get("szDict"), d[1].get("dataType")) != (el.get("szDict"), el.get("dataType")):
                    f.warn("vars", where, f"variable #{el.get('idVariable')} {el.get('szDict')}/{el.get('dataType')}"
                                          f" differs from its declaration {d[0]} "
                                          f"{d[1].get('szDict')}/{d[1].get('dataType')}")
            elif t in ("DSOBJReportVariable", "DSOBJReportConstant"):
                rs = _int(el.get("idSection"))
                oid = _int(el.get("idVariable" if t == "DSOBJReportVariable" else "idConstant"))
                kind = "RV" if t == "DSOBJReportVariable" else "RC"
                if oid not in objects.get(rs, {}):
                    f.warn("refs", where, f"{kind} S{rs}#{oid}: no such object")
                    continue
                d = objects[rs][oid][1].find(f"{ET_NS}Dbref")
                if kind == "RV" and d is not None and d.get("szTable"):
                    f.warn("refs", where, f"RV S{rs}#{oid} is table column {d.get('szTable')}.{d.get('szDict')}: "
                                          "the design tool shows ***MISSING_NAME*** (use RC)")
            elif t == "DSOBJMember" and (el.get("szTmplName") or "").startswith("T"):
                tmpl, iid = el.get("szTmplName"), _int(el.get("idItem"))
                if tmpl != po_tmpl:
                    f.warn("po", where, f"PO member {tmpl}#{iid}, but the report's POTemplate is '{po_tmpl or ''}'")
                elif po_items is None:
                    not_checked.add(tmpl)
                elif iid not in po_items:
                    f.fail("po", where, f"{tmpl} has no item {iid} (items {sorted(po_items)})")
            elif t == "DSOBJReportSection":
                rs = _int(el.get("idSection"))
                if rs not in sections:
                    f.fail("refs", where, f"Do Custom Section: section S{rs} does not exist")
                elif not (_int(sections[rs].get("StyleFlags")) or 0) & 1:
                    f.warn("refs", where, f"Do Custom Section: S{rs} is not a conditional section")
            elif t == "DSOBJBSTableColumn" and view and el.get("szView") != view:
                f.warn("refs", where, f"BC {el.get('szView')} differs from the section's view {view}")

    disabled = lambda off: " in disabled statements" if off else ""  # noqa: E731
    for (table, off), cnt in sorted(iseq_diff.items()):
        f.info("table-io", table, f"{cnt} column references{disabled(off)} carry an iSeq that differs from the "
                                  "table layout (the runtime addresses columns by name)")
    for (table, index, off), cnt in sorted(page_diff.items()):
        f.info("table-io", table, f"{cnt} parameters{disabled(off)} carry a key count that differs from index "
                                  f"{index} of the current table layout")
    if not_checked:
        f.info("layouts", "specs", "not checked (no layout available): " + ", ".join(sorted(not_checked)))
    _clone_check(p, specs, f, refp)
    nobj = sum(len(v) for v in objects.values())
    f.summary = f"{rpt}: {len(sections)} sections, {nobj} objects, {len(links)} events, {len(texts)} texts"


def _table(provider, name):
    if provider is None:
        return None
    try:
        return lookup.table_layout(provider, name, need_types=False)
    except BuildError:
        return None


def _ds(provider, name):
    if provider is None:
        return None
    try:
        return lookup.ds_layout(provider, name)
    except BuildError:
        return None
