"""Report (UBE) generators: a new report from a definition ("ube"), changes to an existing report ("ube_patch")
and a copy of a report under a new name ("ube_clone").

specs.zip of a report:
  RDASPEC/<R>.+.<rectype>.<k1>.<k2>.<k3>.<k4>.xml   design records (1 report, 2 section, 3 object, 5 join, 6 sort,
                                                     7 data selection, 8 output destination, 9 output map)
  RDATEXT/<R>.+.<TextID>.  .xml                     texts that are not data dictionary texts
  GBRLINK/2.<R>.+.<S<n> or empty>.0.<EventID>.xml   event -> event rule spec
  GBRSPEC/<guid>.xml                                event rules (zip comment = record count)
  DSTMPL/<R>.xml                                    report interconnect data structure (optional)
ID counters: RDAReport NextTextID = highest TextID used; a section's NextObjectID = highest ObjectID + 1.
"""
from __future__ import annotations

import re
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from .. import er
from .. import lookup
from ..errors import BuildError
from ..events import REPORT_EVENT_OWNER, REPORT_EVENTS
from ..par import (ET_NS, GBR_HEAD, NS, NS_ATTRS, XML_DECL, Entry, attrs, clock, f9860_row, f9861_row, get_col,
                   manifest_xml, parse_xml, qa, set_col, spec_entries, specs_zip, stamp_from, zip_bytes)
from . import common

LOGFONT0 = ('<et:JdeLogFont height="0" orientation="0" weight="0" charSet="0" outPrecision="0" clipPrecision="0" '
            'quality="0" pitchAndFamily="0" faceName=""/>')
PAGE_WIDTH = 15840     # LETTER landscape
COLUMN_GAP = 180       # twips between columns of a columnar section
# engine-filled objects: ObjectType -> (PropertyFlags, DispLength, Width)
RUNTIME_OBJECTS = {"PAGENUMBER": (4099, 6, 450), "TOTAL_PAGES": (4099, 6, 450), "SYSTEMDATE": (4099, 10, 690),
                   "SYSTEMTIME": (4163, 8, 540), "COMPTITLE": (4163, 30, 2250), "VERSTITLE": (4163, 30, 2250)}
RI_LEN = {T.CHAR: 2, T.DATE: 6, T.MATH: 50}
COL_TYPES = (T.STRING, T.CHAR, T.MATH, T.DATE, T.INT, T.ID)

ER_HELP = """
Event rules: lists of lines, one statement per line.
  // comment (max 80 characters)
  If <a> <op> <b> [And|Or <a> <op> <b>]...   Else   End If      While <cond>   End While    (op = != < > <= >=)
  <target> = <operand>                    <target> = <expression>   (Expression Manager: + - * / ^ ( ),
                                          concat(a, b), rtrim(x), substr(s, 0, 3), add_days(d, n), round(x, 2),
                                          date_today(), ...; text literals 'text' or "text")
  Hide RC <DD> / Show RC <DD> (any column)  Hide RV <DD> / Show RV <DD> (column without table)
  Suppress Section Write    Stop Section Processing    Do Custom Section(RS <conditional section title>)
  Set User Selection(BC F0006.CO, =, PO szCompany_CO, And)   Set Selection Append Flag(Yes|No)
  Set User Sequence(BC F0006.MCU, Descending)                Set Sequence Append Flag(Yes|No)
  Clear User Selection / Clear User Sequence
  F0010.FetchSingle(1) BC F0006.CO = CO, VA rpt_szName_NAME <- NAME     Table I/O (index id in ()):
      = key, <- fetched column, -> written column; Select(n) keys / SelectAll() / FetchNext(n) <- cols /
      Insert() -> cols / Update(n) keys + -> cols / Delete(n) keys
  F0004ValidateUDCValue(D0000204) "00" -> SY, "MC" -> RT, BC F0006.STYL -> KY, VA rpt_cValid_EV01 <- EV01
      business function call; members by member name or DD alias; -> in, <- out, <> in and out
  Call Report(R55DEMO2, ZJDE0001[, Async]) "00001" -> szCompany_CO, VA rpt_x <- mnRows_MATH01
  other system functions: Stop Batch Processing, Hide Section / Show Section, Set UBE Error, Begin Transaction,
      Commit Transaction, Rollback Transaction, Log Message(...), Send Message(...), ...
Operands: VA rpt_<name> (report variables), BC <TABLE>.<DD> (column of the section's view), RV <DD> (column or
  object without table, same section), RC <DD> (any column, Hide/Show only), "literal", SV File_IO_Status,
  CO SUCCESS / ERROR, SV Error_Status, SL DateToday / UserID / VersionName / ReportName / LoginEnvironment,
  PO <member> (needs po_template), RI <member> (needs interconnect), <Blank>, <Null>, <Null Date>.
Events: """ + ", ".join(REPORT_EVENTS) + """ (initialize = Initialize Section, do_section = Do Section,
  end_section = End Section; page/report header and footer events only in their sections)."""

HELP = """Kind "ube": a new report (batch application, OMW type UBE) over business views.

Definition:
  "name"            R + up to 9 characters, e.g. R55DEMO1
  "description"     max 30 characters (the page header prints it)
  "title"           report title text (default: description)
  "po_template"     processing option template T... (members read as PO <field>)
  "interconnect"    [{"field": "szCompany_CO", "dd": "CO", "size": 5}, ...] report interconnect members
                    (prefix sz String + size, c Char, mn MathNumeric, jd Date); read / written as RI <field>
  "call_targets"    {"R55DEMO2": [interconnect members]} of reports called with Call Report that are built in
                    the same change (others: from their exported specs)
  "variables"       [{"name": "rpt_mnRows_MATH01", "dd": "MATH01"}] report variables (rpt_ prefix; datatype /
                    size default to the DD item's)
  "grand_totals"    true = print grand totals
  "page_header"     {"events": {...}}: the standard page header (report name, company, version title, date,
                    time, page) is always generated
  "sections"        [section, ...] top to bottom:
     {"type": "COLUMNAR" (default) | "TABULAR", "title": "...", "view": "V0006A",
      "columns": [{"table": "F0006", "dd": "MCU"}, {"dd": "EV01", "datatype": "Char", "length": 1},
                  {"table": "F0006", "dd": "AN8", "visible": false, "width": 900}]
          a column with table is a business view column (datatype / length from the view unless given);
          without table it is a report variable column filled by event rules (RV <dd>)
      "sort": [["F0006", "CO", "break"], ["F0006", "MCU"]]   "break" = level break on that key
      "data_selection": "BC F0006.CO = \\"00001\\" Or BC F0006.CO = PO szCompany_CO"
          (subjects BC columns; values literals, <Blank>, <Null>, PO members; right-justified keys such as MCU
          are stored padded between '!': "!        1000!")
      "bc_types": {"F0101.AN8": "MathNumeric"}   types of further BC operands used in event rules
      "events": {"initialize": [lines], "do_section": [lines], ...}
      "level_breaks": [{"on": "CO", "header": group, "footer": group}]
      "join": {"parent": 1, "on": [["F0006.CO", "F0010.CO"]]}   runs once per row of an earlier section
      "output": {"table": "F55DEMO1", "operation": "INSERT", "map": [["MCU", "BC F0006.MCU"], ["AMT", "RV AMT"]]}
     }
     group (level-break header / footer, report header / footer, page footer, conditional section) =
       {"title": "...", "objects": [...], "events": {...}} with objects left to right:
         {"label": "F0006.CO", "length": 7}               DD text of a column
         {"text": "Rows:", "dd": "MATH01"}                own text
         {"table": "F0006", "dd": "CO", "length": 5}      business view value
         {"rv": "Row Count", "dd": "MATH01", "datatype": "MathNumeric", "length": 15}   report variable (RV <dd>)
         {"total": "AN8", "type": "SUM" | "CNT" | "AVG" | "MAX"}                         total of a parent column
         {"runtime": "PAGENUMBER" | "TOTAL_PAGES" | "SYSTEMDATE" | "SYSTEMTIME" | "COMPTITLE" | "VERSTITLE"}
       optional "group", "width", "left", "datatype"
  "report_header" / "report_footer" / "page_footer": group
  "conditional_sections": [group]   run only through Do Custom Section(RS <title>)
""" + common.COMMON_KEYS + ER_HELP + """
Example:
  {"name": "R55DEMO1", "description": "Demo Business Units", "variables": [{"name": "rpt_mnRows_MATH01", "dd": "MATH01"}],
   "sections": [{"title": "Business Units", "view": "V0006A",
                 "columns": [{"table": "F0006", "dd": "CO"}, {"table": "F0006", "dd": "MCU"},
                             {"table": "F0006", "dd": "DL01"}, {"dd": "NAME", "datatype": "String", "length": 30}],
                 "sort": [["F0006", "CO", "break"], ["F0006", "MCU"]],
                 "events": {"do_section": [
                    "F0010.FetchSingle(1) BC F0006.CO = CO, VA rpt_szName_NAME <- NAME",
                    "If SV File_IO_Status = CO ERROR", "RV NAME = \\"*** no company ***\\"", "Else",
                    "RV NAME = VA rpt_szName_NAME", "End If",
                    "VA rpt_mnRows_MATH01 = VA rpt_mnRows_MATH01 + 1"]},
                 "level_breaks": [{"on": "CO", "footer": {"title": "Company Total", "objects": [
                    {"text": "Rows:", "dd": "MATH01"}, {"total": "MCU", "type": "CNT"}]}}]}],
   "report_footer": {"title": "Totals", "objects": [{"text": "All rows:", "dd": "MATH01"},
                     {"rv": "Rows", "dd": "MATH01", "datatype": "MathNumeric", "length": 15}],
                     "events": {"do_section": ["RV MATH01 = VA rpt_mnRows_MATH01"]}}}
  (rpt_szName_NAME must be declared in variables too.)
"""

PATCH_HELP = """Kind "ube_patch": change an existing report in place (object name and event rule keys kept, untouched
specs byte-identical). Review the result with diff(source, result).

Definition:
  "source_par_b64"  the report's PAR as base64 (repository PAR or OMW save)
  "texts"           {"<TextID>": "new text"} replaces texts
  "variables"       [{"name": "rpt_mnRows_MATH01", "dd": "MATH01"}] adds report variables
  "columns"         [{"section": 1, "table": "F0006", "dd": "AN8"}] appends a column (field + heading) right of
                    the last visible column of a COLUMNAR section; without table a report variable column (RV <dd>)
  "er"              [{"section": 1, "event": "do_section", ...}] each one of
                      "match": "<statement>", "count": 1, "er": [lines]   replace each matched statement; the line
                                "<<statement>>" puts the matched statement back
                      "match": "<statement>", "delete": true              delete the matched statements
                      "prepend": [lines] / "append": [lines]              insert at the start / end of the event
                      "er": [lines]                                       a new event (error if it has event rules)
                    "<statement>" = one event rule line exactly as describe() shows it (without indentation)
  "bc_types"        {"F0101.AN8": "MathNumeric"} types of BC operands not in the section's view layout
  "po_template_items" / "call_targets"   as for the kind "ube", when the layouts are not in the system
""" + ER_HELP + """
Operands in a patch: BC = the section's view columns; RV <DD> = objects without table (also by object text without
blanks); RC <DD> = columns; VA = report, section and event variables; PO from the report's template; RI from its
interconnect.
Example:
  {"source_par_b64": "...", "texts": {"4": "R55DEMO1"},
   "er": [{"section": 1, "event": "do_section", "match": "RV S3#2(Rows) = [RV Rows]+1",
           "er": ["If SV File_IO_Status = CO SUCCESS", "<<statement>>", "End If"]}]}
"""

CLONE_HELP = """Kind "ube_clone": copy a report PAR to a new object name. Renames the report everywhere (spec keys,
attributes, texts equal to the name), gives every event rule spec a new key (so the copy cannot overwrite the
source's event rules) and rewrites manifest / F9860 / F9861.

Definition:
  "source_par_b64"  the source report's PAR as base64
  "name"            the new name, e.g. R55DEMO2
  "description"     new description (default: the source's; max 60, the page header prints 30)
  "title"           replaces the report title texts equal to the old description
  "system_code"     default "55"
"""


def _dbref(table: str | None, dd: str) -> str:
    return f"<et:Dbref {attrs([('szTable', table), ('szDict', dd)])}/>"


def _snap(twips: float) -> int:
    return int(round(twips / 15.0)) * 15


def _po(specs, defn: dict) -> dict | None:
    name = defn.get("po_template")
    if not name:
        return None
    name = lookup.check_name("po", name, "T55DEMO1")
    if defn.get("po_template_items"):
        items = {}
        for n, it in enumerate(defn["po_template_items"], start=1):
            f = it["field"] if isinstance(it, dict) else str(it)
            items[f] = (int(it.get("item_id", n)) if isinstance(it, dict) else n, T.type_from_field(f) or T.STRING)
        return {"name": name, "items": items}
    ds = lookup.ds_layout(specs, name)
    return {"name": name, "items": {m["name"]: (m["item_id"], m["type"]) for m in ds.members}}


def build_new(defn: dict, specs) -> tuple[str, str, dict[str, str], list[str]]:
    """(report name, description, {specs.zip member: xml}, warnings)."""
    rpt = lookup.check_name("ube", defn.get("name"), "R55DEMO1")
    desc = common.text(defn, "description", rpt, 30)
    if not defn.get("sections"):
        raise BuildError(f"{rpt}: sections are required")
    now = clock()
    warnings: list = []
    files: dict[str, str] = {}
    texts: dict[int, str] = {}
    max_tid = 0
    po = _po(specs, defn)
    ri_members = er.interconnect_items(defn.get("interconnect", []), rpt)
    ri = {"name": rpt, "items": {f: (i, t) for f, (i, t, _) in ri_members.items()}} if ri_members else None
    targets = defn.get("call_targets") or {}

    def mkctx(**kw) -> dict:
        return er.new_context(specs, warnings=warnings, call_targets=targets, now=now, po=po, ri=ri, **kw)

    def spec(key: str, body: str) -> None:
        n = f"RDASPEC/{rpt}.+.{key}.xml"
        if n in files:
            raise BuildError(f"{rpt}: spec {key} written twice")
        files[n] = f'{XML_DECL}<RDASPEC Report="{rpt}" Version="+" {NS_ATTRS}><RDARecord>{body}</RDARecord></RDASPEC>'

    def tid(text: str | None = None) -> int:
        nonlocal max_tid
        max_tid += 1
        if text is not None:
            texts[max_tid] = text
        return max_tid

    def obj(pairs: list, dbref: str = "") -> str:
        return f"<RDAObject {attrs(pairs)}>{dbref}{LOGFONT0}</RDAObject>"

    def section(sid, view, stype, top, height, text_id, next_oid, max_hdr_lines, space_style, prop=1, parent=None,
                style=0, tab_flags=None) -> None:
        a = attrs([
            ("SectionID", sid), ("ViewName", view), ("PropertyFlags", prop), ("TabularPropertyFlags", tab_flags),
            ("SectionType", stype), ("StyleFlags", style), ("LeftCoordinate", 0), ("TopCoordinate", top),
            ("Width", PAGE_WIDTH), ("Height", height), ("TextID", text_id), ("ObjectID", sid),
            ("NextObjectID", next_oid), ("PointSize", 0), ("ScaleFactor", 0),
            ("ParentSectionID", parent and parent[0]),
            ("TriggerSectionID", parent[0] if parent and parent[1] is not None else None),
            ("TriggerObjectID", parent and parent[1]),
            ("MaxColumnHeaderLines", max_hdr_lines), ("NumOfRowItems", 0), ("SpaceStyleFlag", space_style)])
        spec(f"2.{sid}.0.0.0", f"<RDASection {a}>{LOGFONT0}</RDASection>")

    def sorts_and_select(sid: int, sort_keys: list, selection: str | None = None, ctx: dict | None = None) -> None:
        spec(f"6.{sid}.1.0.0", f'<RDASort SectionID="{sid}" ObjectID="1"/>')
        for i, key in enumerate(sort_keys, start=2):
            if not isinstance(key, (list, tuple)) or len(key) < 2:
                raise BuildError(f"section {sid}: sort keys are [table, dd] or [table, dd, \"break\"]")
            table, dd, *opt = key
            lb = ' PropertyFlags="1"' if "break" in opt else ""
            spec(f"6.{sid}.{i}.0.0", f'<RDASort SectionID="{sid}" ObjectID="{i}" SortOrder="A"{lb}>'
                                     f"{_dbref(str(table).upper(), str(dd).upper())}</RDASort>")
        if not selection:
            spec(f"7.{sid}.0.0.0", f'<RDASelect SelectionFlag="false" SectionID="{sid}"><CRE_HEADER/></RDASelect>')
            return
        for m in re.finditer(rf"({er.ER_OPERAND})\s*(?:!=|<=|>=|=|<|>)\s*({er.ER_OPERAND})", selection):
            if not m.group(1).startswith("BC "):
                raise BuildError(f"section {sid} data_selection: subject must be a BC column, not {m.group(1)}")
            if m.group(2).startswith(("VA ", "BC ", "RV ", "SV ", "CO ")):
                raise BuildError(f"section {sid} data_selection: value must be a literal, <Blank>/<Null> or PO "
                                 f"member, not {m.group(2)}")
        body, _ = er.criteria(selection, ctx, f"section {sid} data_selection")
        spec(f"7.{sid}.0.0.0", f'<RDASelect SectionID="{sid}">{er.cre_header(ctx["view"], body, now)}</RDASelect>')

    def event_spec(link_name: str, link_attrs: str, body: str) -> None:
        g = str(uuid.uuid4())
        files[f"GBRSPEC/{g}.xml"] = f'{XML_DECL}<GBRSPEC szEventSpecKey="{g}" {NS_ATTRS}>{body}</GBRSPEC>'
        files[f"GBRLINK/{link_name}"] = (f'{XML_DECL}<GBRLink ProductType="RDA" ApplicationID="{rpt}" VersionID="+" '
                                         f'{link_attrs} EventSpecKey="{g}" {NS_ATTRS}/>')

    def events(sid: int, evs: dict, ctx: dict, owner: str) -> None:
        for ev, lines in (evs or {}).items():
            if ev not in REPORT_EVENTS:
                raise BuildError(f"section {sid}: unsupported event {ev}; supported: {', '.join(REPORT_EVENTS)}")
            if REPORT_EVENT_OWNER.get(ev, owner) != owner:
                raise BuildError(f"section {sid} ({owner}): event {ev} belongs to {REPORT_EVENT_OWNER[ev]} sections")
            event_spec(f"2.{rpt}.+.S{sid}.0.{REPORT_EVENTS[ev]}.xml",
                       f'FormOrSectionID="S{sid}" EventID="{REPORT_EVENTS[ev]}"',
                       GBR_HEAD + "".join(er.compile_lines(common.lines(lines, f"S{sid} {ev}"), ctx)))

    def group_section(sid, view, gdef, top, prop, parent, bc, cols, stype="GROUP", style=0) -> int:
        """Level-break header/footer or other group section; objects left to right on one line."""
        if not isinstance(gdef, dict) or not gdef.get("title"):
            raise BuildError(f"section {sid}: a group section needs a title")
        g_tid = tid(gdef["title"])
        left, oid, rv = 195, 0, {}
        for seq, it in enumerate(gdef.get("objects") or [], start=1):
            oid += 1
            if "left" in it:
                left = int(it["left"])
            dlen = int(it["length"]) if "length" in it else None
            dtype = T.er_type(it.get("datatype")) or T.STRING
            if "runtime" in it:
                if it["runtime"] not in RUNTIME_OBJECTS:
                    raise BuildError(f"section {sid}: runtime object {it['runtime']} (known: {', '.join(RUNTIME_OBJECTS)})")
                pf, rlen, width = RUNTIME_OBJECTS[it["runtime"]]
                width = it.get("width") or width
                spec(f"3.{sid}.{seq}.0.0", obj([
                    ("SectionID", sid), ("SequenceID", seq), ("PropertyFlags", pf), ("ObjectType", it["runtime"]),
                    ("LeftCoordinate", left), ("TopCoordinate", 90), ("Width", width), ("Height", 240),
                    ("DataType", "NoType"), ("DispLength", dlen or rlen), ("TextID", tid(f"Variable {oid:06d}")),
                    ("ObjectID", oid), ("PointSize", 0), ("Justify", "CENTER"), ("TotalType", "SUM")]))
                left += width + 150
                continue
            if "total" in it:
                if parent is None:
                    raise BuildError(f"section {sid}: total objects only in level-break footers")
                if it["total"] not in cols:
                    raise BuildError(f"section {sid}: total of {it['total']} - no such column in section {parent[0]}")
                ttype = it.get("type", "SUM")
                if ttype not in ("SUM", "CNT", "AVG", "MAX"):
                    raise BuildError(f"section {sid}: total type {ttype} (SUM, CNT, AVG or MAX)")
                src_oid, src_left, src_width, src_vis = cols[it["total"]]
                width = it.get("width") or 1395
                if src_vis:
                    left = max(left, src_left + src_width - width)
                spec(f"3.{sid}.{seq}.0.0", obj([
                    ("SectionID", sid), ("SequenceID", seq), ("PropertyFlags", 3), ("ObjectType", "VARIABLE"),
                    ("DBGroup", it.get("group")), ("LeftCoordinate", left), ("TopCoordinate", 90),
                    ("Width", width), ("Height", 240), ("DataType", "MathNumeric"), ("DispLength", dlen or 15),
                    ("DisplayStyle", 4), ("TextID", tid()), ("ObjectID", oid), ("PointSize", 0),
                    ("Justify", "CENTER"), ("TotalType", ttype), ("SourceSectionID", parent[0]),
                    ("SourceObjectID", src_oid)],
                    _dbref(None, it.get("dd", "CNTF" if ttype == "CNT" else it["total"]))))
                left += width + 150
                continue
            if "label" in it:
                table, dd = str(it["label"]).upper().split(".")
                otype, pf, dbref, text = "CONSTANT", 3, _dbref(table, dd), None
                dlen = dlen or 13       # a label without DispLength does not print
                width = it.get("width") or 1005
            elif "text" in it:
                if not it.get("dd"):
                    raise BuildError(f"section {sid}: text object {it['text']!r} needs dd (e.g. MATH01)")
                otype, pf, dbref, text = "CONSTANT", 4099, _dbref(None, it["dd"]), it["text"]
                dlen = dlen or len(text)
                width = it.get("width") or max(600, _snap(len(text) * 75))
            elif it.get("table"):
                table, dd = str(it["table"]).upper(), str(it["dd"]).upper()
                if view and "datatype" not in it or dlen is None:
                    vt = _view_col(specs, view, table, dd, warnings) if view else None
                    if vt:
                        dtype = T.er_type(it.get("datatype")) or vt[0]
                        dlen = dlen or vt[1]
                otype, pf, dbref, text = "VARIABLE", 1, _dbref(table, dd), None
                bc[(table, dd)] = dtype
                width = it.get("width") or max(450, _snap((dlen or 10) * 97))
            elif it.get("rv"):
                otype, pf, dbref, text = "VARIABLE", 36867, _dbref(None, it["dd"]), it["rv"]
                if it["dd"] in rv:
                    raise BuildError(f"section {sid}: duplicate RV {it['dd']}")
                rv[it["dd"]] = (oid, dtype)
                width = it.get("width") or max(450, _snap((dlen or 10) * 97))
            else:
                raise BuildError(f"section {sid}: object {it} is none of label, text, table, rv, total, runtime")
            spec(f"3.{sid}.{seq}.0.0", obj([
                ("SectionID", sid), ("SequenceID", seq), ("PropertyFlags", pf), ("ObjectType", otype),
                ("DBGroup", it.get("group")), ("LeftCoordinate", left), ("TopCoordinate", 90), ("Width", width),
                ("Height", 240), ("DataType", dtype), ("DispLength", dlen), ("TextID", tid(text)),
                ("ObjectID", oid), ("PointSize", 0), ("Justify", "CENTER"), ("TotalType", "SUM")], dbref))
            left += width + 150
        height = 420
        section(sid, view, stype, top, height, g_tid, oid + 1, 0, 0, prop, parent, style)
        sorts_and_select(sid, [])
        owner = {9: "LB_HEADER", 3: "LB_FOOTER"}.get(prop, "GROUP") if stype == "GROUP" else stype
        events(sid, gdef.get("events", {}), mkctx(sid=sid, view=view, va=va, bc=bc, rv=rv, rc={}, rs=rs), owner)
        return height

    # report variables (VA rpt_*): one GBRSPEC without GBREvent / GBROPTIONS, linked as event 65535
    va: dict[str, tuple[str, str]] = {}
    for i, v in enumerate(defn.get("variables", []), start=1):
        name, x, typ = er.variable_xml(i, v, 4, "rpt_", rpt, specs)
        if name in va:
            raise BuildError(f"{rpt}: duplicate variable {name}")
        va[name] = (x, typ)
    if va:
        event_spec(f"2.{rpt}.+..0.65535.xml", 'EventID="65535"', "".join(
            f"<GBRVAR szVariableName={qa(n)}>{x}</GBRVAR>" for n, (x, _) in va.items()))

    tid(defn.get("title") or desc)  # 1: report title
    tid()                            # 2: not used by the report design tool

    # standard page header (section 2)
    ph_tid = tid("Page Header")
    name_w = max(660, _snap(82.5 * len(rpt)))
    ph = [("CONSTANT", 4099, 90, 60, name_w, "String", len(rpt), rpt, "CENTER"),
          ("COMPTITLE", 4163, 6225, 60, 2250, "NoType", 30, "Variable 000002", "CENTER"),
          ("VERSTITLE", 4163, 6225, 360, 2250, "NoType", 30, "Variable 000003", "CENTER"),
          ("SYSTEMDATE", 4099, 13410, 60, 690, "NoType", 10, "Variable 000004", "CENTER"),
          ("SYSTEMTIME", 4163, 14175, 60, 540, "NoType", 8, "Variable 000005", None),
          ("PAGENUMBER", 4099, 14265, 360, 450, "NoType", 6, "Variable 000006", "CENTER"),
          ("CONSTANT", 4099, 13410, 360, 405, "String", 6, "Page -", "CENTER")]
    for seq, (otype, prop, left, top, width, dtype, dlen, text, just) in enumerate(ph, start=1):
        spec(f"3.2.{seq}.0.0", obj([
            ("SectionID", 2), ("SequenceID", seq), ("PropertyFlags", prop), ("ObjectType", otype),
            ("LeftCoordinate", left), ("TopCoordinate", top), ("Width", width), ("Height", 240),
            ("DataType", dtype), ("DispLength", dlen), ("TextID", tid(text)), ("ObjectID", seq),
            ("PointSize", 0), ("Justify", just), ("TotalType", "SUM")]))
    section(2, None, "PAGE_HEADER", 0, 1500, ph_tid, len(ph) + 1, 0, 0)
    sorts_and_select(2, [])

    top = 1590
    sdefs = defn["sections"]
    sids = [1] + list(range(3, len(sdefs) + 2))
    next_sid = max(sids + [2]) + 1
    n_children = sum(("header" in lb) + ("footer" in lb) for s in sdefs for lb in s.get("level_breaks", []))
    first_cond = next_sid + n_children + sum(k in defn for k in ("report_footer", "report_header", "page_footer"))
    rs: dict[str, int] = {}
    for i, cdef in enumerate(defn.get("conditional_sections", [])):
        if cdef.get("title") in rs:
            raise BuildError(f"duplicate conditional section title {cdef.get('title')}")
        rs[cdef.get("title")] = first_cond + i
    events(2, (defn.get("page_header") or {}).get("events", {}),
           mkctx(sid=2, view=None, va=va, bc={}, rv={}, rc={}, rs=rs), "PAGE_HEADER")
    join_kids: dict[int, list[int]] = {}
    for csid, sdef in zip(sids, sdefs):
        if "join" in sdef:
            pi = int(sdef["join"]["parent"])
            if not 1 <= pi <= sids.index(csid):
                raise BuildError(f"section {csid}: join parent must be an earlier section (1-based index)")
            if sdef.get("level_breaks"):
                raise BuildError(f"section {csid}: level breaks in a joined section are not supported")
            join_kids.setdefault(sids[pi - 1], []).append(csid)
    join_top: dict[int, int] = {}
    for sid, sdef in zip(sids, sdefs):
        stype = str(sdef.get("type", "COLUMNAR")).upper()
        if stype not in ("COLUMNAR", "TABULAR"):
            raise BuildError(f"section {sid}: type COLUMNAR or TABULAR")
        if stype == "TABULAR" and (sdef.get("level_breaks") or "join" in sdef or "output" in sdef):
            raise BuildError(f"section {sid}: TABULAR sections take level breaks from sort keys only")
        view = lookup.check_name("view", sdef.get("view"), "V0006A")
        if not sdef.get("title"):
            raise BuildError(f"section {sid}: title is required")
        s_tid = tid(sdef["title"])
        oid, left = 0, 0
        bc = {}
        try:   # every column of the view is a BC operand
            bc = {k: v[0] for k, v in lookup.view_columns(specs, view).items() if v[0]}
        except BuildError as e:
            warnings.append(f"section {sid}: {e}")
        bc |= {tuple(str(k).upper().split(".")): T.er_type(v) or v for k, v in sdef.get("bc_types", {}).items()}
        rv: dict[str, tuple[int, str]] = {}
        rc: dict[str, tuple[int, str]] = {}
        fld: dict[str, int] = {}
        cols: dict[str, tuple[int, int, int, bool]] = {}
        col_ttype: dict[str, str] = {}
        for lb in sdef.get("level_breaks", []):
            for it in (lb.get("footer") or {}).get("objects", []):
                if "total" in it and it.get("type", "SUM") != "SUM":
                    col_ttype.setdefault(it["total"], it["type"])
        if not sdef.get("columns"):
            raise BuildError(f"section {sid}: columns are required")
        for seq, col in enumerate(sdef["columns"], start=1):
            dd = str(col.get("dd", "")).upper()
            table = str(col["table"]).upper() if col.get("table") else None
            if not dd:
                raise BuildError(f"section {sid}: every column needs dd")
            dtype, dlen = T.er_type(col.get("datatype")), col.get("length")
            if table and (dtype is None or dlen is None):
                vt = _view_col(specs, view, table, dd, warnings)
                if vt:
                    dtype, dlen = dtype or vt[0], dlen or vt[1]
            if not table and (dtype is None or dlen is None):
                d = lookup.dd_info(specs, dd)
                if d:
                    dtype, dlen = dtype or d["type"], dlen or d["length"]
            if dtype is None or not dlen:
                raise BuildError(f"section {sid} column {table + '.' if table else ''}{dd}: give datatype and length")
            dlen = int(dlen)
            width = col.get("width") or max(1140, _snap(dlen * 75 + 720))
            if dd in rc:
                raise BuildError(f"section {sid}: duplicate column {dd}")
            rc[dd] = (oid + 2, dtype)
            fld[dd] = oid + 1
            if table:
                bc[(table, dd)] = dtype
            else:
                rv[dd] = (oid + 1, dtype)
            dbref = _dbref(table, dd)
            f_tid, f_hdr, h_tid, h_hdr = tid(), tid(), tid(), tid()
            vis = 1 if col.get("visible", True) else 0
            cols[dd] = (oid + 1, left, width, bool(vis))
            spec(f"3.{sid}.{seq}.0.0", obj([
                ("SectionID", sid), ("SequenceID", seq), ("PropertyFlags", vis), ("ObjectType", "VARIABLE"),
                ("LeftCoordinate", left), ("TopCoordinate", 450), ("Width", width), ("Height", 240),
                ("DataType", dtype), ("DispLength", dlen), ("TextID", f_tid),
                ("ColumnHeaderTextID", f_hdr), ("ObjectID", oid + 1), ("PointSize", 0), ("Justify", "CENTER"),
                ("TotalType", col_ttype.get(dd, "SUM"))], dbref))
            spec(f"3.{sid}.{seq}.1.0", obj([
                ("SectionID", sid), ("SequenceID", seq), ("ObjectSequence", 1), ("PropertyFlags", vis),
                ("ObjectType", "CONSTANT"), ("StyleFlags", 1), ("LeftCoordinate", left), ("TopCoordinate", 0),
                ("Width", width), ("Height", 450), ("DataType", "String"), ("DisplayStyle", 1),
                ("TextID", h_tid), ("ColumnHeaderTextID", h_hdr), ("ObjectID", oid + 2), ("PointSize", 0),
                ("Justify", "CENTER"), ("TotalType", "SUM")], dbref))
            oid += 2
            if vis:
                left += width + COLUMN_GAP
        if left - COLUMN_GAP > PAGE_WIDTH:
            warnings.append(f"section {sid} columns are {left - COLUMN_GAP} twips wide (page {PAGE_WIDTH})")
        sec_ctx = mkctx(sid=sid, view=view, va=va, bc=bc, rv=rv, rc=rc, rs=rs)
        sorts_and_select(sid, sdef.get("sort", []), sdef.get("data_selection"), sec_ctx)
        events(sid, sdef.get("events", {}), sec_ctx, stype)
        join_parent = None
        if "join" in sdef:
            join_parent = (sids[int(sdef["join"]["parent"]) - 1], None)
            for j, (child, par_col) in enumerate(sdef["join"]["on"], start=1):
                (ct, cd), (pt, pd) = str(child).upper().split("."), str(par_col).upper().split(".")
                spec(f"5.{sid}.{j}.0.0", f'<RDAJoin SectionID="{sid}" ObjectID="{j}"><RDAChildDBRef szTable="{ct}" '
                                       f'szDict="{cd}"/><RDAParentDBRef szTable="{pt}" szDict="{pd}"/></RDAJoin>')
        if "output" in sdef:
            _output(sid, sdef["output"], rv, bc, spec)
        s_top = join_top.get(sid, top)
        child_top = s_top + 1050
        last_top = None
        headers, footers = [], []
        for lb in sdef.get("level_breaks", []):
            on = str(lb.get("on", "")).upper()
            if on not in fld:
                raise BuildError(f"section {sid}: level break on {on} - no such column")
            if not any(str(k[1]).upper() == on and "break" in k[2:] for k in sdef.get("sort", [])):
                raise BuildError(f"section {sid}: level break on {on} needs sort key [table, \"{on}\", \"break\"]")
            if "header" in lb:
                headers.append((lb["header"], 9, fld[on]))
            if "footer" in lb:
                footers.append((lb["footer"], 3, fld[on]))
        for gdef, prop, trigger in headers + footers[::-1]:
            last_top = child_top
            child_top += max(1005, group_section(next_sid, view, gdef, child_top, prop, (sid, trigger), bc, cols)) + 90
            next_sid += 1
        for kid in join_kids.get(sid, []):
            last_top = join_top[kid] = child_top
            child_top += 1005 + 90
        height = last_top + 1080 - s_top if last_top else 1005
        section(sid, view, stype, s_top, height, s_tid, oid + 1, 2, 17, parent=join_parent,
                tab_flags=sdef.get("tabular_flags", 1) if stype == "TABULAR" else None)
        if sid not in join_top:
            top += height + 90

    if "report_footer" in defn:
        top += max(1005, group_section(next_sid, None, defn["report_footer"], top, 1, None, {}, {},
                                       "REPORT_FOOTER")) + 90
        next_sid += 1
    for key, stype in (("report_header", "REPORT_HEADER"), ("page_footer", "PAGE_FOOTER")):
        if key in defn:
            top += max(1005, group_section(next_sid, None, defn[key], top, 1, None, {}, {}, stype)) + 90
            next_sid += 1
    for cdef in defn.get("conditional_sections", []):
        if next_sid != rs[cdef.get("title")]:
            raise BuildError(f"conditional section {cdef.get('title')} got ID {next_sid}")
        top += max(1005, group_section(next_sid, None, cdef, top, 1, None, {}, {}, "GROUP", style=1)) + 90
        next_sid += 1

    rpt_flags = 4 if defn.get("grand_totals") else 0
    po_attr = f' POTemplate="{po["name"]}"' if po else ""
    if ri_members:
        lens = {f: (2 * (it["size"] + 1) if t == T.STRING else RI_LEN[t]) for f, (_, t, it) in ri_members.items()}
        details = "".join(
            f"<DSTemplateDetail {attrs([('ItemID', i), ('DisplaySequence', i - 1), ('CopyWord', 'EMPTY'), ('DDAlias', it['dd']), ('FieldName', f), ('LengthInVersData', lens[f])])}/>"
            for f, (i, _, it) in ri_members.items())
        files[f"DSTMPL/{rpt}.xml"] = (
            f'{XML_DECL}<DSTemplate DsTemplateName="{rpt}" TemplateType="RDA" ShortTemplateName="UBE {rpt}" '
            f'FullTemplateName="RDA DS {rpt}" Owner="*EVEREST" SystemCode="00" NextItemID="{len(ri_members) + 1}" '
            f'LengthInVersData="{sum(lens.values())}" {NS_ATTRS}><DSTemplateDetails>{details}</DSTemplateDetails>'
            "</DSTemplate>")
        po_attr += f' DSName="{rpt}"'
    spec("1.0.0.0.0", f'<RDAReport PropertyFlags="{rpt_flags}" ReportFlags="0"{po_attr} SourceStyleFlags="0" '
                      f'LimitRowsValue="0" ScaleFactor="0" NextTextID="{max_tid}" SubSysWaitTime="0" '
                      f'PaperType="LETTER"><RDAPrintInfo PageSize="1" PageWidth="12240" PageHeight="15840" '
                      f'PageOrientation="2"/><et:JdeLogFont height="-9" orientation="0" charSet="1"/></RDAReport>')
    for t, text in texts.items():
        files[f"RDATEXT/{rpt}.+.{t}.  .xml"] = (f'{XML_DECL}<RDAText Report="{rpt}" Version="+" TextID="{t}" '
                                               f"{NS_ATTRS}>{escape(text)}</RDAText>")
    for n, x in files.items():
        try:
            ET.fromstring(x.encode("utf-8"))
        except ET.ParseError as e:
            raise BuildError(f"internal error: {n} is not well-formed: {e}") from None
    return rpt, desc, files, warnings


def _view_col(specs, view: str, table: str, dd: str, warnings: list) -> tuple | None:
    try:
        cols = lookup.view_columns(specs, view)
    except BuildError as e:
        warnings.append(str(e))
        return None
    if (table, dd) not in cols:
        raise BuildError(f"{table}.{dd} is not a column of business view {view}")
    return cols[(table, dd)]


def _output(sid: int, out: dict, rv: dict, bc: dict, spec) -> None:
    """Section database output: RDADest (target table or flat file) and one RDAMap per target column."""
    op = str(out.get("operation", "INSERT")).upper()
    if op not in ("INSERT", "UPDATE_ONLY", "DELETE_ONLY", "INSERT_OR_UPDATE"):
        raise BuildError(f"section {sid}: output operation {op} not supported")
    flat = out.get("flat_file")
    if bool(flat) == bool(out.get("table")):
        raise BuildError(f"section {sid}: output needs exactly one of table / flat_file")
    dest = [("SectionID", sid), ("TableName", out.get("table")), ("FlatFileFlag", "true" if flat else None),
            ("Operation", None if op == "INSERT" else op), ("FlatFilePath", flat)]
    spec(f"8.{sid}.1.0.0", f"<RDADest {attrs(dest)}/>")
    for seq, m in enumerate(out.get("map") or [], start=1):
        target, source = (None, m) if flat else m
        head = f'SectionID="{sid}" SourceSectionID="{sid}" TargetObjectID="1"'
        tgt = (f'<TargetFlatFile Sequence="{seq}"/>' if flat else
               f'<RDATargetDBRef szTable="{out["table"]}" szDict="{target}"/>')
        if source.startswith("RV "):
            if source[3:] not in rv:
                raise BuildError(f"section {sid}: output source {source} - no such column without table")
            spec(f"9.{sid}.1.0.{seq}", f'<RDAMap {head} SourceObjectID="{rv[source[3:]][0]}" '
                                       f'SequenceID="{seq}" Derived="true">{tgt}</RDAMap>')
        else:
            st_, sd = source.removeprefix("BC ").split(".")
            if (st_, sd) not in bc:
                raise BuildError(f"section {sid}: output source {source} - not a section column")
            spec(f"9.{sid}.1.0.{seq}", f'<RDAMap {head} SourceObjectID="0" SequenceID="{seq}">{tgt}'
                                       f'<RDASourceDBRef szTable="{st_}" szDict="{sd}"/></RDAMap>')


def _spec_sort_key(n: str) -> tuple:
    d, f = n.split("/", 1)
    order = {"GBRSPEC": 0, "GBRLINK": 1, "RDATEXT": 2, "RDASPEC": 3, "DSTMPL": 4}[d]
    nums = tuple(int(p) for p in f.split(".")[2:] if p.strip().isdigit())
    return order, nums


@api.register("ube", "new report: name R55..., description, variables, sections [{title, view, columns, sort, "
                     "data_selection, events, level_breaks}], report_footer, po_template, interconnect", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    rpt, desc, files, warnings = build_new(defn, specs)
    sy = common.system_code(defn)
    st = stamp_from(defn)
    inner = specs_zip([(n, files[n]) for n in sorted(files, key=_spec_sort_key)], st.zip_time)
    f9860 = f9860_row("UBE", rpt, desc, sy, st, (("SIMID1", str(defn.get("po_template") or "").upper()),))
    manifest = manifest_xml("UBE", rpt, desc, ["specs.zip", "F9860.xml", "F9861.xml"], newline=False)
    par = zip_bytes([Entry(n, b, st.zip_time) for n, b in (
        ("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")), ("F9861.xml", f9861_row(rpt, st).encode("utf-8")),
        ("manifest.xml", manifest))])
    nsec = sum(1 for n in files if n.startswith("RDASPEC/") and ".+.2." in n)
    nev = sum(1 for n in files if n.startswith("GBRLINK/"))
    return api.BuildResult("ube", rpt, "UBE", par, warnings=warnings, summary=[
        f"{rpt}: {nsec} sections, {nev} event rule specs, {len(files)} spec files",
        "after the restore: create a version and run it"])


# --- patch ------------------------------------------------------------------------------------------------------
TAG_RE = re.compile(r"<(/?)([\w:]+)[^>]*?(/?)>")


def top_level_spans(xml: str) -> list[tuple[int, int]]:
    """(start, end) of every child element of the root, in document order."""
    spans, depth, start = [], 0, 0
    first = xml.index("?>") + 2 if xml.startswith("<?") else 0
    for m in TAG_RE.finditer(xml, first):
        if m.group(0).startswith(("<!--", "<?")):
            continue
        closing, selfclosing = m.group(1) == "/", m.group(3) == "/"
        if closing:
            depth -= 1
            if depth == 1:
                spans.append((start, m.end()))
        else:
            if depth == 1:
                start = m.start()
                if selfclosing:
                    spans.append((start, m.end()))
            if not selfclosing:
                depth += 1
    return spans


def er_splice(xml: str, edit: dict, ctx: dict, where: str, names: dict) -> tuple[str, str]:
    """Apply one event rule edit to a GBRSPEC document; (new xml, summary)."""
    from ..read import render_statement

    if "match" in edit:
        spans = top_level_spans(xml)
        stmts = list(parse_xml(xml))
        if len(spans) != len(stmts):
            raise BuildError(f"{where}: statement scan mismatch ({len(spans)} vs {len(stmts)})")
        want = str(edit["match"]).strip()
        hits = [i for i, st in enumerate(stmts) if (render_statement(st, names) or "").strip() == want]
        if len(hits) != int(edit.get("count", 1)):
            shown = [render_statement(st, names) for st in stmts]
            raise BuildError(f"{where}: '{want}' matches {len(hits)} statements, expected {edit.get('count', 1)} "
                             f"(statements: {[s for s in shown if s][:40]})")
        lines = [] if edit.get("delete") else common.lines(edit.get("er", []), f"{where} er")
        for i in reversed(hits):
            a, b = spans[i]
            xml = xml[:a] + "".join(er.compile_lines(lines, dict(ctx, statement=xml[a:b]))) + xml[b:]
        return xml, f"{len(hits)} x '{want}' " + ("deleted" if not lines else f"-> {len(lines)} lines")
    if "prepend" in edit:
        spans = top_level_spans(xml)
        stmts = list(parse_xml(xml))
        head = 0
        while head < len(stmts) and stmts[head].tag.split("}")[-1] in ("GBREvent", "GBROPTIONS", "GBRVAR"):
            head += 1
        at = spans[head][0] if head < len(spans) else xml.rindex("</GBRSPEC>")
        lines = common.lines(edit["prepend"], f"{where} prepend")
        return xml[:at] + "".join(er.compile_lines(lines, ctx)) + xml[at:], f"{len(lines)} lines prepended"
    lines = common.lines(edit.get("append") or edit.get("er") or [], f"{where} er")
    return (xml.replace("</GBRSPEC>", "".join(er.compile_lines(lines, ctx)) + "</GBRSPEC>"),
            f"{len(lines)} lines {'appended' if 'append' in edit else 'written'}")


@api.register("ube_patch", "change an existing report: source_par_b64, texts, variables, columns, er edits "
                           "(match / prepend / append)", PATCH_HELP)
def patch(defn: dict, specs) -> api.BuildResult:
    from ..read import names_of
    specs = lookup.with_new_objects(specs, defn)
    p = common.source_par(defn)
    if p.type != "UBE":
        raise BuildError(f"source_par_b64 is a {p.type or 'unknown'} PAR, not a report (UBE)")
    rpt = p.object
    names = list(p.specs)
    files = {n: p.specs[n].decode("utf-8") for n in names}
    changed: set[str] = set()
    added: list[str] = []
    summary: list[str] = []
    warnings: list[str] = []
    now = clock()

    def put(n: str, xml: str) -> None:
        try:
            parse_xml(xml)
        except ET.ParseError as e:
            raise BuildError(f"internal error: {n} is not well-formed: {e}") from None
        if n in names:
            changed.add(n)
        elif n not in added:
            added.append(n)
        files[n] = xml

    def rspec(key: str) -> str:
        return f"RDASPEC/{rpt}.+.{key}.xml"

    def rec(n: str) -> ET.Element:
        return parse_xml(files[n])[0][0]

    def set_attr(n: str, attr: str, value) -> None:
        xml, k = re.subn(rf'(\s{attr}=")[^"]*(")', rf"\g<1>{value}\g<2>", files[n], count=1)
        if not k:
            raise BuildError(f"{n}: no attribute {attr}")
        put(n, xml)

    def find_link(sid: int | None, eid: int) -> str | None:
        own = f'FormOrSectionID="S{sid}"' if sid is not None else None
        hits = [n for n in files if n.startswith("GBRLINK/") and f'EventID="{eid}"' in files[n]
                and ((own in files[n]) if own else "FormOrSectionID=" not in files[n])]
        if len(hits) > 1:
            raise BuildError(f"S{sid} event {eid}: {len(hits)} event links")
        return hits[0] if hits else None

    def new_event(sid: int | None, eid: int, head: str) -> str:
        g = str(uuid.uuid4())
        owner = f'FormOrSectionID="S{sid}" ' if sid is not None else ""
        put(f"GBRLINK/2.{rpt}.+.{'S' + str(sid) if sid is not None else ''}.0.{eid}.xml",
            f'{XML_DECL}<GBRLink ProductType="RDA" ApplicationID="{rpt}" VersionID="+" {owner}EventID="{eid}" '
            f'EventSpecKey="{g}" {NS_ATTRS}/>')
        put(f"GBRSPEC/{g}.xml", f'{XML_DECL}<GBRSPEC szEventSpecKey="{g}" {NS_ATTRS}>{head}</GBRSPEC>')
        return f"GBRSPEC/{g}.xml"

    def event_spec(link: str) -> str:
        return "GBRSPEC/" + re.search(r'EventSpecKey="([^"]+)"', files[link]).group(1) + ".xml"

    rpt_n = rspec("1.0.0.0.0")
    if rpt_n not in files:
        raise BuildError(f"{rpt}: no report record {rpt_n}")
    next_tid = int(rec(rpt_n).get("NextTextID"))
    report_text: dict[str, str] = {}
    for n in files:
        if n.startswith("RDATEXT/"):
            t = parse_xml(files[n])
            report_text[t.get("TextID")] = (t.text or "").strip()
    sections = {int(e.get("SectionID")): e for e in (rec(n) for n in files if n.startswith(f"RDASPEC/{rpt}.+.2."))}

    def objects(sid: int) -> list[tuple[str, ET.Element]]:
        return [(n, rec(n)) for n in sorted(files) if n.startswith(f"RDASPEC/{rpt}.+.3.{sid}.")]

    def dbref(e: ET.Element):
        d = e.find(f"{ET_NS}Dbref")
        return (d.get("szTable"), d.get("szDict")) if d is not None else (None, None)

    def view_cols(view: str | None) -> dict:
        if not view:
            return {}
        try:
            return lookup.view_columns(specs, view)
        except BuildError:
            return {}

    po = None
    po_name = rec(rpt_n).get("POTemplate")
    if po_name:
        try:
            po = _po(specs, dict(defn, po_template=po_name))
        except BuildError as e:
            if "PO " in str(defn.get("er", [])):
                warnings.append(f"PO operands unavailable: {e}")
    ri = None
    if (ds := rec(rpt_n).get("DSName")) and f"DSTMPL/{ds}.xml" in files:
        items = {}
        for d in parse_xml(files[f"DSTMPL/{ds}.xml"]).iter(f"{NS}DSTemplateDetail"):
            items[d.get("FieldName")] = (int(d.get("ItemID")), T.type_from_field(d.get("FieldName")) or T.STRING)
        ri = {"name": ds, "items": items}
    bc_types = {tuple(str(k).upper().split(".")): T.er_type(v) or v for k, v in defn.get("bc_types", {}).items()}

    def context(sid: int) -> dict:
        if sid not in sections:
            raise BuildError(f"{rpt} has no section {sid} (sections: {', '.join(map(str, sorted(sections)))})")
        view = sections[sid].get("ViewName")
        va: dict = {}
        for owner in (None, sid):
            if link := find_link(owner, 65535):
                va |= er.gbr_vars(files[event_spec(link)])
        bc = {k: v[0] for k, v in view_cols(view).items()}
        rv: dict = {}
        rc: dict = {}
        ftype: dict = {}
        for _, e in objects(sid):
            table, dd = dbref(e)
            if e.get("ObjectType") == "VARIABLE" and dd and e.get("ObjectSequence") is None:
                ftype[dd] = e.get("DataType") or "String"
                if table:
                    bc[(table, dd)] = ftype[dd]
                else:
                    for k in (dd, re.sub(r"\W", "", report_text.get(e.get("TextID")) or "")):
                        if k:
                            rv.setdefault(k, (int(e.get("ObjectID")), ftype[dd]))
            elif e.get("ObjectType") == "CONSTANT" and e.get("ObjectSequence") == "1" and dd:
                rc.setdefault(dd, (int(e.get("ObjectID")), ""))
        rc = {k: (o, ftype.get(k, "String")) for k, (o, _) in rc.items()}
        rs = {report_text.get(e.get("TextID")): s for s, e in sections.items() if e.get("StyleFlags") == "1"}
        return er.new_context(specs, sid=sid, view=view, va=va, bc=bc | bc_types, rv=rv, rc=rc, rs=rs, po=po, ri=ri,
                              warnings=warnings, call_targets=defn.get("call_targets") or {}, now=now)

    for tid_, value in (defn.get("texts") or {}).items():
        hits = [n for n in names if n.startswith("RDATEXT/") and f' TextID="{tid_}" ' in files[n]]
        if len(hits) != 1:
            raise BuildError(f"text {tid_}: {len(hits)} text records (texts that are data dictionary texts have none)")
        n = hits[0]
        old = re.search(r">([^<]*)</RDAText>", files[n]).group(1)
        put(n, files[n].replace(f">{old}</RDAText>", f">{escape(str(value))}</RDAText>"))
        summary.append(f"text {tid_}: {old!r} -> {value!r}")

    if defn.get("variables"):
        link = find_link(None, 65535)
        n = event_spec(link) if link else new_event(None, 65535, "")
        have = er.gbr_vars(files[n])
        all_ids = [int(x) for x in re.findall(r'<DSOBJVariable idVariable="(\d+)"', "".join(
            v for k, v in files.items() if k.startswith("GBRSPEC/")))]
        next_id = max(all_ids, default=0)
        decl = []
        for v in defn["variables"]:
            if str(v.get("name")) in have:
                raise BuildError(f"report variable {v.get('name')} already exists")
            next_id += 1
            name, x, typ = er.variable_xml(next_id, v, 4, "rpt_", rpt, specs)
            have[name] = (x, typ)
            decl.append(f"<GBRVAR szVariableName={qa(name)}>{x}</GBRVAR>")
            summary.append(f"variable {name} ({v['dd']} {typ}) = id {next_id}")
        put(n, files[n].replace("</GBRSPEC>", "".join(decl) + "</GBRSPEC>"))

    for col in defn.get("columns", []):
        sid = int(col["section"])
        table = str(col["table"]).upper() if col.get("table") else None
        dd = str(col["dd"]).upper()
        where = f"S{sid} column {table or 'RV'}.{dd}"
        sec_n = rspec(f"2.{sid}.0.0.0")
        sect = sections.get(sid)
        if sect is None or sect.get("SectionType") != "COLUMNAR":
            raise BuildError(f"{where}: section {sid} is not a COLUMNAR section of {rpt}")
        objs = objects(sid)
        fields = [e for _, e in objs if e.get("ObjectType") == "VARIABLE" and e.get("ObjectSequence") is None]
        heads = [e for _, e in objs if e.get("ObjectType") == "CONSTANT" and e.get("ObjectSequence") == "1"]
        if any(dbref(e) == (table, dd) for e in fields):
            raise BuildError(f"{where}: already a column of section {sid}")
        known = view_cols(sect.get("ViewName"))
        if table and known and (table, dd) not in known:
            raise BuildError(f"{where}: not a column of {sect.get('ViewName')}")
        dd_info = lookup.dd_info(specs, dd) if not table else None
        dtype = T.er_type(col.get("datatype")) or (known.get((table, dd)) or (None,))[0] or (dd_info or {}).get("type")
        dlen = col.get("length") or (known.get((table, dd)) or (None, None))[1] or (dd_info or {}).get("length")
        if not dtype or not dlen:
            raise BuildError(f"{where}: give datatype and length (no layout of {sect.get('ViewName')})")
        if table and not known:
            warnings.append(f"{where}: no layout of {sect.get('ViewName')} - column not checked against the view")
        seq = max((int(e.get("SequenceID")) for _, e in objs), default=0) + 1
        oid = int(sect.get("NextObjectID"))
        vis = [e for e in fields if int(e.get("PropertyFlags", "0")) & 1]
        left = max((int(e.get("LeftCoordinate")) + int(e.get("Width")) + COLUMN_GAP for e in vis), default=0)
        width = col.get("width") or max(1140, _snap(int(dlen) * 75 + 720))
        f_top, f_h = (fields[-1].get("TopCoordinate"), fields[-1].get("Height")) if fields else (450, 240)
        h_top, h_h = (heads[-1].get("TopCoordinate"), heads[-1].get("Height")) if heads else (0, 450)
        tids = list(range(next_tid + 1, next_tid + 5))
        next_tid += 4
        flag = 1 if col.get("visible", True) else 0
        ref = _dbref(table, dd)
        for key, pairs in (
                (f"3.{sid}.{seq}.0.0", [
                    ("SectionID", sid), ("SequenceID", seq), ("PropertyFlags", flag), ("ObjectType", "VARIABLE"),
                    ("LeftCoordinate", left), ("TopCoordinate", f_top), ("Width", width), ("Height", f_h),
                    ("DataType", dtype), ("DispLength", dlen), ("TextID", tids[0]), ("ColumnHeaderTextID", tids[1]),
                    ("ObjectID", oid), ("PointSize", 0), ("Justify", "CENTER"), ("TotalType", "SUM")]),
                (f"3.{sid}.{seq}.1.0", [
                    ("SectionID", sid), ("SequenceID", seq), ("ObjectSequence", 1), ("PropertyFlags", flag),
                    ("ObjectType", "CONSTANT"), ("StyleFlags", 1), ("LeftCoordinate", left), ("TopCoordinate", h_top),
                    ("Width", width), ("Height", h_h), ("DataType", "String"), ("DisplayStyle", 1),
                    ("TextID", tids[2]), ("ColumnHeaderTextID", tids[3]), ("ObjectID", oid + 1), ("PointSize", 0),
                    ("Justify", "CENTER"), ("TotalType", "SUM")])):
            put(rspec(key), f'{XML_DECL}<RDASPEC Report="{rpt}" Version="+" {NS_ATTRS}><RDARecord>'
                            f"<RDAObject {attrs(pairs)}>{ref}{LOGFONT0}</RDAObject></RDARecord></RDASPEC>")
        set_attr(sec_n, "NextObjectID", oid + 2)
        sections[sid] = rec(sec_n)
        if flag and left + width > PAGE_WIDTH:
            warnings.append(f"{where}: section is now {left + width} twips wide (page {PAGE_WIDTH})")
        summary.append(f"{where}: sequence {seq}, objects {oid}/{oid + 1}, left {left}, width {width}"
                       + ("" if table else f" (report variable column: RV {dd})"))

    rnames = names_of(p)
    for edit in defn.get("er", []):
        sid, event = edit.get("section"), edit.get("event")
        if event not in REPORT_EVENTS:
            raise BuildError(f"unsupported event {event}; supported: {', '.join(REPORT_EVENTS)}")
        if sid is None:
            raise BuildError(f"er edit {event}: section is required")
        eid = REPORT_EVENTS[event]
        where = f"S{sid} {event}"
        ctx = context(int(sid))
        link = find_link(int(sid), eid)
        if link:
            n = event_spec(link)
            if "er" in edit and "match" not in edit:
                raise BuildError(f"{where}: the event already has event rules - use append, prepend or match")
        elif "match" in edit:
            raise BuildError(f"{where}: no event rules to match")
        else:
            n = new_event(int(sid), eid, GBR_HEAD)
            summary.append(f"{where}: new event")
        ctx["va"] |= er.gbr_vars(files[n])
        xml, what = er_splice(files[n], edit, ctx, where, rnames)
        put(n, xml)
        summary.append(f"{where}: {what}")

    if next_tid != int(rec(rpt_n).get("NextTextID")):
        set_attr(rpt_n, "NextTextID", next_tid)
    order = names + sorted(added, key=_spec_sort_key)
    data = {n: (files[n].encode("utf-8") if n in changed or n in added else p.specs[n]) for n in order}
    par = p.rebuild(spec_entries(p, data, changed | set(added), order, now.timetuple()[:6]))
    summary.insert(0, f"{rpt}: {len(changed)} spec files changed, {len(added)} added")
    return api.BuildResult("ube_patch", rpt, "UBE", par, summary=summary, warnings=warnings)


# --- clone ------------------------------------------------------------------------------------------------------
GUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@api.register("ube_clone", "copy a report to a new name: source_par_b64, name, description, title", CLONE_HELP)
def clone(defn: dict, specs) -> api.BuildResult:
    p = common.source_par(defn)
    if p.type != "UBE":
        raise BuildError(f"source_par_b64 is a {p.type or 'unknown'} PAR; ube_clone copies reports (UBE)")
    if "F9860.xml" not in p.members or "F9861.xml" not in p.members:
        raise BuildError("source_par_b64: clone a repository PAR or OMW save (with F9860.xml / F9861.xml)")
    new = lookup.check_name("ube", defn.get("name"), "R55DEMO2")
    old = p.object
    if new == old:
        raise BuildError("the new name equals the source's name")
    f9860 = p.text("F9860.xml")
    old_desc = get_col(f9860, "SIMD")
    desc = str(defn.get("description") or old_desc)
    title = defn.get("title")
    warnings = []
    if len(desc) > 60:
        raise BuildError("description max 60 characters")
    if len(desc) > 30:
        warnings.append("description longer than 30 characters: standard page headers truncate it")
    names = list(p.specs)
    guids = {g for n in names for g in GUID_RE.findall(n)}
    guid_map = {g: str(uuid.uuid4()) for g in sorted(guids)}

    def rename_text(t: str) -> str:
        t = re.sub(rf'(\b\w+=")({re.escape(old)})(")', rf"\g<1>{new}\g<3>", t)
        t = re.sub(rf'(\b(?:ShortTemplateName|FullTemplateName)="[^"]*?)\b{re.escape(old)}\b', rf"\g<1>{new}", t)
        t = t.replace(f">{old}<", f">{new}<")
        for g_old, g_new in guid_map.items():
            t = t.replace(g_old, g_new)
        return t

    def rename_path(n: str) -> str:
        parts = n.split("/")
        fname = re.sub(rf"(^|\.){re.escape(old)}\.", rf"\g<1>{new}.", parts[-1], count=1)
        for g_old, g_new in guid_map.items():
            fname = fname.replace(g_old, g_new)
        return "/".join(parts[:-1] + [fname])

    title_hits = 0
    texts: dict[str, str] = {}
    for n in names:
        t = rename_text(p.specs[n].decode("utf-8"))
        if title and n.startswith("RDATEXT/") and f">{escape(old_desc)}</RDAText>" in t:
            t = t.replace(f">{escape(old_desc)}</RDAText>", f">{escape(str(title))}</RDAText>")
            title_hits += 1
        if re.search(rf"(?<![\w]){re.escape(old)}(?![\w])", t):
            warnings.append(f"'{old}' still present in {n}")
        texts[n] = t
    # constants showing the report name are sized for the old name: widen them for a longer name
    name_ids = {re.search(r'TextID="(\d+)"', t).group(1) for n, t in texts.items()
                if n.startswith("RDATEXT/") and t.endswith(f">{new}</RDAText>") and re.search(r'TextID="(\d+)"', t)}
    for n, t in texts.items():
        m = re.search(r'ObjectType="CONSTANT"[^>]*?Width="(\d+)"[^>]*?DispLength="(\d+)"[^>]*?TextID="(\d+)"', t)
        if n.startswith("RDASPEC/") and m and m.group(3) in name_ids and int(m.group(2)) < len(new):
            w, dl = int(m.group(1)), int(m.group(2))
            t = t.replace(f'Width="{w}"', f'Width="{round(w * len(new) / dl)}"', 1)
            texts[n] = t.replace(f'DispLength="{dl}"', f'DispLength="{len(new)}"', 1)
    entries = []
    for n in names:
        nn = rename_path(n)
        data = texts[n].encode("utf-8")
        comment = p.spec_info[n][1]
        if n.startswith("GBRSPEC/"):
            from ..par import er_line_count
            comment = er_line_count(data)
        entries.append(Entry(nn, data, p.spec_info[n][0], comment))
    st = stamp_from(defn)
    sy = common.system_code(defn)
    for c, v in (("SIOBNM", new), ("SIMD", desc), ("SISY", sy), ("SISYR", sy), ("SIAPPLID", "0"),
                 ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        f9860 = set_col(f9860, c, v)
    f9861 = p.text("F9861.xml")
    for c, v in (("SIOBNM", new), ("SIDM", st.jd), ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        f9861 = set_col(f9861, c, v)
    q = lambda s: escape(s, {"'": "&apos;"})  # noqa: E731
    manifest = p.manifest.replace(f"name='UBE_{old}_'", f"name='UBE_{new}_'")
    manifest = manifest.replace(f"file='UBE_{old}_60_99.par'", f"file='UBE_{new}_60_99.par'")
    manifest = manifest.replace(f"id='{old}'", f"id='{new}'").replace(f"description='{q(old_desc)}'",
                                                                     f"description='{q(desc)}'")
    if re.search(rf"(?:id='|UBE_){re.escape(old)}\b", manifest):
        raise BuildError("the manifest still names the source report")
    members = {"specs.zip": zip_bytes(entries), "F9860.xml": f9860.encode("utf-8"),
               "F9861.xml": f9861.encode("utf-8"), "manifest.xml": manifest.encode("utf-16")}
    par = zip_bytes([Entry(n, members.get(n, p.members[n]), st.zip_time) for n in p.members])
    return api.BuildResult("ube_clone", new, "UBE", par, warnings=warnings, summary=[
        f"{old} -> {new}: {len(names)} spec files, {len(guid_map)} new event rule keys, "
        f"title texts replaced: {title_hits}"])
