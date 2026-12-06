"""Change an existing interactive application in place ("appl_patch").

The object name, the event rule spec keys and every untouched spec file stay byte-identical; the outer PAR
members (F9860 / F9861 / F9865 / manifest) are kept. New object ids come from FDAForm (or FDASubForm)
NextObjectId / NextPersistentObjectID and new text ids from FDAApplication NextTextId; both counters are advanced.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from .. import er
from .. import lookup
from ..errors import BuildError
from ..events import COMBO_EVENTS, CONTROL_EVENTS, FORM_EVENTS, TOGGLE_EVENTS, TREE_EVENTS
from ..par import GBR_HEAD, clock, local, parse_xml, qa, spec_entries
from . import common
from .appl import (BUTTONS, DD_OPTIONS, FI_LEN, call_form_xml, dbref, default_size, fda_xml, fdatext_xml, flags,
                   gbr_files, obj_name, po_operands)
from .ube import er_splice

FI_PREFIX = {T.STRING: "sz", T.CHAR: "c", T.MATH: "mn", T.DATE: "jd"}

HELP = """Kind "appl_patch": change an existing interactive application (OMW type APPL) in place. The object, its
event rule keys and every untouched spec file stay as they are. Review the result with diff(source, result).

Definition:
  "source_par_b64"  the application's PAR as base64 (OMW save or repository PAR)
  "texts"           {"<TextId>": "new text"} replaces texts
  "forms"           {"<form>": {changes}} per form (W... or S...):
    "variables"     [{"name": "frm_mnCount", "dd": "MATH01"}] form variables (VA frm_...; datatype / size
                    default to the data dictionary item's)
    "filters"       [{"name": "Type", "table": "F55DEMO1", "dd": "DCTO", "label": "Type", "compare": "EQ",
                      "top": 9, "label_left": 340, "edit_left": 445, "label_width": 64, "width": 33}]
                    QBE filters (edit + label) at an explicit free position (no overlap with other controls)
    "fields"        [{"name": "Notes", "table": "F55DEMO1", "dd": "DL01", "label": "Notes", "top": 63,
                      "label_left": 26, "edit_left": 128, "label_width": 78, "width": 128}]
                    data fields on any form type; no "table" = non-database field typed from the data dictionary;
                    "hidden": true = hidden edit without label
    "interconnect"  [{"dd": "DL01", "field": "szDescription", "bc": "F55DEMO1.DL01"}] new form interconnect
                    members ("field" defaults to the prefix + the data dictionary C name, "bc" maps it to a column
                    of the form's view). Added before any event rules are compiled, so a Call Form in another
                    form of the same patch can pass the new members
    "columns"       [{"table": "F55DEMO1", "dd": "MATH01", "title": "Amount", "hidden": false, "width": 10}]
                    grid columns appended after the existing ones
    "er"            [{"object": "Grid", "event": "row_exit_changed_asynch", "append": [lines]},
                     {"object": "HC Find", "event": "button_clicked", "match": "<statement>", "er": [lines]},
                     {"object": null, "event": "dialog_is_initialized", "prepend": [lines]}, ...]
                    object: null = form event, "Grid", "HC <button or exit>", "FC <control>", "GC <column>",
                    "PB <push button>", "TP <tab page title>"; each edit is one of
                      "match": "<statement>", "count": 1, "er": [lines]   replace each matched statement
                                                                          ("<<statement>>" = the matched one)
                      "match": "<statement>", "delete": true              delete the matched statements
                      "prepend" / "append": [lines]                       insert at the start / end of the event
                                                                          (created when missing)
                      "er": [lines]                                       a new event (error if it has rules)
                    "<statement>" = one event rule line exactly as describe() shows it
  "call_targets"    {"W55DEMO2A": [interconnect members]} as for the kind "appl"

Operands come from the existing specs: FC <control> / GC <column> = the override text without non-word
characters (else the data dictionary description) or the DD alias; HC <item> = Select, OK, Find, Add, Copy,
Delete, Close, Cancel or a custom exit's label; PB = push button label; TP = tab page title; FI <member> of the
form's data structure; BC <table>.<dd> of the form's views; VA form variables; PO members of the application's
processing option template; Call Form targets are the application's own forms (from the PAR) or other forms'
data structure layouts.
Example:
  {"source_par_b64": "...", "texts": {"2002": "Work With Demo Rows"},
   "forms": {"W55DEMO1A": {
      "filters": [{"name": "DocType", "table": "F55DEMO1", "dd": "DCTO", "label": "Doc Type", "top": 9,
                   "label_left": 340, "edit_left": 445}],
      "er": [{"object": "Grid", "event": "row_is_selected", "append": ["VA frm_MCU = GC BusinessUnit"]}]}}}
"""


def _record(xml: str) -> ET.Element:
    """The single record element inside <FDA><FDARecord>."""
    root = parse_xml(xml)
    for el in root:
        if local(el.tag) == "FDARecord" and len(el):
            return el[0]
    raise BuildError("unexpected FDA spec layout (no FDARecord)")


def _dbref(el: ET.Element) -> tuple[str | None, str | None]:
    for c in el:
        if local(c.tag) == "Dbref":
            return c.get("szTable") or None, c.get("szDict")
    return None, None


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class Patch:
    """The application's spec files as text, with change tracking."""

    def __init__(self, p, specs, defn: dict):
        self.p, self.specs, self.defn = p, specs, defn
        self.app = p.object
        self.names = list(p.specs)
        self.files = {n: p.specs[n].decode("utf-8") for n in self.names}
        self.changed: set[str] = set()
        self.added: list[str] = []
        self.summary: list[str] = []
        self.warnings: list[str] = []
        self.now = clock()
        self.po = None
        app_rec = self.fda_name("1..0.0.0")
        if app_rec not in self.files:
            raise BuildError(f"{self.app}: no application record {app_rec}")
        self.app_el = _record(self.files[app_rec])
        self.next_tid = int(self.app_el.get("NextTextId") or 2000)

    def fda_name(self, key: str) -> str:
        return f"FDASPEC/{self.app}.{key}.xml"

    def text(self, tid) -> str | None:
        n = f"FDATEXT/{self.app}.{tid}.  .xml"
        if tid is None or n not in self.files:
            return None
        return parse_xml(self.files[n]).text or ""

    def put(self, name: str, xml: str) -> None:
        try:
            parse_xml(xml)
        except ET.ParseError as e:
            raise BuildError(f"internal error: {name} is not well-formed: {e}") from None
        if name in self.names:
            self.changed.add(name)
        elif name not in self.added:
            self.added.append(name)
        self.files[name] = xml

    def fda(self, key: str, body: str) -> None:
        name = self.fda_name(key)
        if name in self.files:
            raise BuildError(f"{self.app}: spec record {key} exists already")
        self.put(name, fda_xml(self.app, body))

    def set_attr(self, name: str, attr: str, value: object) -> None:
        xml, n = re.subn(rf'(\s{attr}=")[^"]*(")', rf"\g<1>{value}\g<2>", self.files[name], count=1)
        if not n:
            raise BuildError(f"{name}: no attribute {attr}")
        self.put(name, xml)

    def tid(self, text: str | None) -> int:
        t = self.next_tid
        self.next_tid += 1
        if text is not None:
            self.put(f"FDATEXT/{self.app}.{t}.  .xml", fdatext_xml(self.app, t, str(text)))
        return t

    def records(self, rtype: int, form: str) -> list[tuple[str, ET.Element]]:
        pre = f"FDASPEC/{self.app}.{rtype}.{form}."
        return [(n, _record(self.files[n])) for n in self.names + self.added if n.startswith(pre)]

    def ds_members(self, form: str) -> dict[str, tuple[int, str]]:
        n = f"DSTMPL/{form}.xml"
        if n not in self.files:
            return {}
        out = {}
        for d in parse_xml(self.files[n]).iter():
            if local(d.tag) == "DSTemplateDetail":
                out[d.get("FieldName")] = (int(d.get("ItemID")), T.type_from_field(d.get("FieldName")) or T.STRING)
        return out

    def dd_type(self, alias: str, where: str) -> tuple[str, int]:
        d = common.dd_item(self.specs, alias, where)
        return d["type"], d["length"] or default_size(d["type"])


class FormCtx:
    """Compile context and layout facts of one existing form."""

    def __init__(self, pt: Patch, form: str):
        self.form = form
        self.rec_name = pt.fda_name(f"2.{form}.0.0.0")
        self.subform = False
        if self.rec_name not in pt.files:
            self.rec_name = pt.fda_name(f"17.{form}.0.0.0")
            self.subform = True
        if self.rec_name not in pt.files:
            raise BuildError(f"{pt.app} has no form {form}")
        frm = _record(pt.files[self.rec_name])
        self.counter = "NextPersistentObjectID" if self.subform else "NextObjectId"
        self.view = frm.get("BusinessViewName") or ""
        self.ctls = pt.records(3, form)
        grid = next((e for _, e in self.ctls if local(e.tag) == "FDAGridControl"), None)
        self.gview = grid.get("BusinessViewName") if grid is not None else None
        self.grid_oid = int(grid.get("ObjectId")) if grid is not None else None
        self.pc = grid is not None and grid.get("ControlType") == "PC"
        self.cols: dict = {}
        self.view_of: dict = {}
        for v in [x for x in (self.view, self.gview) if x]:
            vc = lookup.view_columns(pt.specs, v)
            for k, val in vc.items():
                self.cols.setdefault(k, val)
                self.view_of.setdefault(k, v)
        if self.gview:      # BC of the grid tables resolves to the grid view, header tables to the form view
            for k in lookup.view_columns(pt.specs, self.gview):
                self.view_of[k] = self.gview
        self.pt = pt

    def desc(self, dd: str) -> str | None:
        d = lookup.dd_info(self.pt.specs, dd)
        return d["description"] if d and d.get("description") else None

    def col_type(self, table: str | None, dd: str | None, where: str) -> tuple[str, int]:
        """(type, size) of a control's or column's data item: view column, table column, data dictionary."""
        typ, size = self.cols.get((table, dd), (None, None))
        if typ is None and table:
            try:
                c = lookup.table_layout(self.pt.specs, table, need_types=False).cols.get(dd)
            except BuildError:
                c = None
            if c:
                typ, size = c[1], size or c[2]
        if typ is None or not size:
            d = lookup.dd_info(self.pt.specs, dd) if dd else None
            if d:
                typ, size = typ or d["type"], size or d["length"]
        if typ is None:
            raise BuildError(f"{where}: type of {table or ''}.{dd} unknown (not a column of "
                             f"{self.view or self.gview or 'the form views'} and no data dictionary item)")
        return typ, size or default_size(typ)

    def build(self) -> dict:
        pt, form = self.pt, self.form

        def names(override: bool, tid, dd: str | None) -> list[str]:
            out = []
            if override and (t := pt.text(tid)):
                out.append(obj_name(t.replace("&", "")))
            elif dd and (d := self.desc(dd)):
                out.append(obj_name(d))
            if dd:
                out.append(dd)
            return [n for n in out if n]

        fc: dict = {}
        self.toggles, self.combos = set(), set()
        pb, tp, tabs = {}, {}, {}
        for _, e in self.ctls:
            tag, ctype = local(e.tag), e.get("ControlType")
            t, dd = _dbref(e)
            oid = int(e.get("ObjectId") or 0)
            where = f"{form} control {oid}"
            if tag == "FDAEditControl":
                for k in names(e.get("OverrideTextFlag") == "true", e.get("TextId"), dd):
                    fc.setdefault(k, (oid, self.col_type(t, dd, where)[0]))
            elif tag in ("FDACheckBoxControl", "FDARadioButtonControl") or ctype == "COMBOBOX":
                typ = self.col_type(t, dd, where)[0] if dd else T.STRING
                for k in names(True, e.get("TextId"), dd)[:1]:
                    fc.setdefault(k, (oid, typ))
                    (self.combos if ctype == "COMBOBOX" else self.toggles).add(k)
            elif ctype == "PUSHBUTTON" and (txt := pt.text(e.get("TextId"))):
                pb.setdefault(obj_name(txt.replace("&", "")), (oid, txt))
            elif ctype == "TAB":
                tabs.setdefault("Tab", oid)
        for _, e in pt.records(13, form):
            if (txt := pt.text(e.get("TabPageTitleId"))):
                tp.setdefault(obj_name(txt), int(e.get("ObjectId")))
        gc: dict = {}
        for _, e in pt.records(5, form):
            t, dd = _dbref(e)
            oid = int(e.get("ObjectID"))
            for k in names(e.get("OverrideText") == "true", e.get("ColumnTitleId"), dd):
                gc.setdefault(k, (oid, self.col_type(t, dd, f"{form} column {oid}")[0]))
        hc: dict = {}
        for _, e in pt.records(9, form):
            o, cmd = int(e.get("ObjectId")), e.get("CommandId")
            if cmd:
                for n, (c, _, _, label) in BUTTONS.items():
                    if str(c) == cmd:
                        hc.setdefault(n, (o, label))
            elif (t := pt.text(e.get("TextId"))) and int(e.get("StyleFlags") or 0) & 1 == 0:
                label = re.split(r"\s{2,}", t.strip())[0]
                hc.setdefault(obj_name(label.replace("&", "")), (o, label))
        bc = {k: v[0] for k, v in self.cols.items() if v[0]}

        def call_form(t_app: str, t_form: str, version, maps: list, ctx: dict, line: str) -> str:
            t_app, t_form = t_app.upper(), t_form.upper()
            if t_app == pt.app:
                members = pt.ds_members(t_form)
                if not members and f"DSTMPL/{t_form}.xml" not in pt.files:
                    if not any(n.startswith(pt.fda_name(f"2.{t_form}.")) for n in pt.files):
                        raise BuildError(f"ER: {pt.app} has no form {t_form}: {line}")
            else:
                targets = {str(k).upper(): v for k, v in (pt.defn.get("call_targets") or {}).items()}
                if t_form in targets:
                    items = er.interconnect_items(targets[t_form], f"call target {t_form}")
                    members = {f: (i, t) for f, (i, t, _) in items.items()}
                else:
                    ds = lookup.ds_layout(pt.specs, t_form)
                    members = {m["name"]: (m["item_id"], m["type"]) for m in ds.members}
            return call_form_xml(t_app, t_form, version, members, maps, ctx, line)

        va: dict = {}
        link = f"GBRLINK/1.{pt.app}..{form}.0.65535.xml"
        if link in pt.files:
            key = re.search(r'EventSpecKey="([^"]+)"', pt.files[link]).group(1)
            va = er.gbr_vars(pt.files.get(f"GBRSPEC/{key}.xml", ""))
        self.ctx = er.new_context(
            pt.specs, view=self.view, gview=self.gview, form=form, va=va, bc=bc, bc_view=dict(self.view_of), fc=fc,
            gc=gc, fi=dict(pt.ds_members(form)), hc=hc, pb=pb, sf={}, grid_oid=self.grid_oid, subform=self.subform,
            sid=form, call_form=call_form, po=pt.po, tabs=tabs, tp=tp, tv={}, pc=self.pc, warnings=pt.warnings,
            now=pt.now)
        return self.ctx


# --- changes -----------------------------------------------------------------------------------------------------
def add_columns(pt: Patch, fx: FormCtx, columns: list) -> None:
    form, ctx = fx.form, fx.ctx
    next_oid = int(_record(pt.files[fx.rec_name]).get(fx.counter))
    if fx.grid_oid is None:
        raise BuildError(f"{form}: the form has no grid")
    seq = max((int(e.get("SequenceNumber")) for _, e in pt.records(5, form)), default=0)
    for c in columns:
        if not isinstance(c, dict) or not c.get("table") or not c.get("dd"):
            raise BuildError(f"{form}: every new column needs table and dd")
        table, dd = str(c["table"]).upper(), str(c["dd"]).upper()
        where = f"{form} column {table}.{dd}"
        if (table, dd) not in fx.cols or fx.view_of.get((table, dd)) != fx.gview:
            raise BuildError(f"{where}: not a column of the grid view {fx.gview}")
        if any(_dbref(e) == (table, dd) for _, e in pt.records(5, form)):
            raise BuildError(f"{where}: already in the grid")
        typ, size = fx.col_type(table, dd, where)
        seq, oid = seq + 1, next_oid
        next_oid += 1
        title = c.get("title")
        t_attr = f'OverrideText="true" ColumnTitleId="{pt.tid(title)}"' if title else f'ColumnTitleId="{pt.tid(None)}"'
        cflags = (143360 if c.get("hidden") else 14336) | flags(c.get("dd_options", []), DD_OPTIONS, "dd_options")
        vis = "" if c.get("hidden") else 'Visible="true" '
        pt.fda(f"5.{form}.{fx.grid_oid}.0.{seq}",
               f'<FDAColumn FormName="{form}" GridID="{fx.grid_oid}" SequenceNumber="{seq}" ObjectID="{oid}" {t_attr} '
               f'NumberOfTextChar="{c.get("width") or max(size, 6)}" {vis}InputCapable="'
               f'{"true" if c.get("input", True) else "false"}" SortOrder="A" Flags="{cflags}">{dbref(table, dd)}'
               "<et:DdOverrides/></FDAColumn>")
        name = obj_name(title or fx.desc(dd) or dd)
        for k in (name, dd):
            ctx["gc"].setdefault(k, (oid, typ))
        ctx["bc"].setdefault((table, dd), typ)
        pt.summary.append(f"{form}: grid column {seq} {name} = {table}.{dd}"
                          + (" (hidden)" if c.get("hidden") else "") + f" (object {oid})")
    pt.set_attr(fx.rec_name, fx.counter, next_oid)


def add_edits(pt: Patch, fx: FormCtx, items: list, filt: bool) -> None:
    """QBE filters (edit with CompareStyle + label) or data fields (edit + label) at explicit positions."""
    form, ctx = fx.form, fx.ctx
    kind = "filter" if filt else "field"
    next_oid = int(_record(pt.files[fx.rec_name]).get(fx.counter))
    ctls = pt.records(3, form)
    rects = [(int(e.get("LeftCoordinate", 0)), int(e.get("TopCoordinate", 0)), int(e.get("Width", 0)),
              int(e.get("Height", 0)), e) for _, e in ctls]
    boxes = [r for r in rects if r[4].get("ControlType") == "GROUPBOX"]
    solid = [r[:4] for r in rects if r[4].get("ControlType") not in ("GROUPBOX", "TEXTVAR")
             and local(r[4].tag) not in ("FDAHyperButtonControl", "FDAHyperControl")]
    rec_no = max((int(n.split(".")[-4]) for n, _ in ctls), default=0)
    tab = max((int(e.get("TabOrderIndex", 0)) for _, e in ctls), default=0)
    edits = [e for _, e in ctls if local(e.tag) == "FDAEditControl"]
    existing = [e for e in edits if bool(e.get("CompareStyle")) == filt]
    group = max((int(e.get("DBGroupID", 0)) for _, e in ctls), default=0)
    cg = int(existing[0].get("CGStyle", 0)) & ~0x2000 if existing else 0     # 0x2000 needs et:DdOverrides
    for f in items:
        if not isinstance(f, dict) or not f.get("name") or not f.get("dd"):
            raise BuildError(f"{form}: every new {kind} needs name and dd")
        dd = str(f["dd"]).upper()
        table = str(f["table"]).upper() if f.get("table") else None
        where = f"{form} {kind} {f['name']}"
        if table:
            if (table, dd) not in fx.cols:
                raise BuildError(f"{where}: {table}.{dd} is not a column of {fx.gview or fx.view}")
            if not filt and any(_dbref(e) == (table, dd) and not e.get("CompareStyle") for e in edits):
                raise BuildError(f"{where}: {table}.{dd} already has a field on the form")
            typ, size = fx.col_type(table, dd, where)
        elif filt:
            raise BuildError(f"{where}: a filter needs a table column")
        else:
            typ, size = pt.dd_type(dd, where)
        hidden = bool(f.get("hidden")) and not filt
        if "top" not in f or "edit_left" not in f:
            raise BuildError(f"{where}: top and edit_left are required (a free position on the form)")
        top, el = int(f["top"]), int(f["edit_left"])
        ll = f.get("label_left")
        lw, width = int(f.get("label_width", 64)), int(f.get("width") or min(200, max(30, 8 * size + 9)))
        if not hidden and ll is None:
            raise BuildError(f"{where}: label_left is required")
        for r in ([] if hidden else [(int(ll), top, lw, 11)]) + [(el, top, width, 12)]:
            if any(_overlaps(r, s) for s in solid):
                raise BuildError(f"{where}: position {r} (left, top, width, height) overlaps an existing control")
            if boxes and not any(b[0] <= r[0] and r[0] + r[2] <= b[0] + b[2] and b[1] <= r[1]
                                 and r[1] + r[3] <= b[1] + b[3] for b in boxes):
                pt.warnings.append(f"{where}: {r} is outside the group box")
            solid.append(r)
        key = obj_name(str(f["name"]))
        if key in ctx["fc"]:
            raise BuildError(f"{where}: control name {key} already exists")
        group += 1
        e_oid = next_oid
        l_oid = None if hidden else next_oid + 1
        next_oid += 1 if hidden else 2
        # the form's own layout: edit without override text (TextId reserved, no text), label = STATIC with
        # override text and the DD alias, both in their own DBGroupID; StandardFlags 0x3800 = enabled in all
        # modes, 0x80000000 = not a database item, 0x20000 = hidden
        sflags = 0x3800 | (0 if table else 0x80000000) | (0x20000 if hidden else 0) \
            | flags(f.get("dd_options", []), DD_OPTIONS, "dd_options")
        cmp = f'CompareStyle={qa(f.get("compare", "EQ"))} ' if filt else ""
        rec_no, tab = rec_no + 1, tab + 1
        pt.fda(f"3.{form}.{rec_no}.0.0",
               f'<FDAEditControl {cmp}FormName="{form}" TabOrderIndex="{tab}" '
               f'DBGroupID="{group}" LeftCoordinate="{el}" TopCoordinate="{top}" Width="{width}" Height="12" '
               f'WinStyleFlag="{1082261632 if hidden else 1350762624}" TextId="{pt.tid(None)}" ObjectId="{e_oid}" '
               f'WindowItemId="{5000 + e_oid}" StandardFlags="{sflags}"' + (f' CGStyle="{cg}"' if cg else "")
               + f'>{dbref(table, dd)}</FDAEditControl>')
        if l_oid:
            rec_no, tab = rec_no + 1, tab + 1
            pt.fda(f"3.{form}.{rec_no}.0.0",
                   f'<FDAControl ControlType="STATIC" FormName="{form}" TabOrderIndex="{tab}" DBGroupID="{group}" '
                   f'LeftCoordinate="{ll}" TopCoordinate="{top}" Width="{lw}" Height="11" WinStyleFlag="1342177280" '
                   f'OverrideTextFlag="true" TextId="{pt.tid(f.get("label", f["name"]))}" ObjectId="{l_oid}" '
                   f'WindowItemId="{5000 + l_oid}" StandardFlags="14336"><et:Dbref szDict="{dd}"/></FDAControl>')
        ctx["fc"][key] = (e_oid, typ)
        pt.summary.append(f"{form}: {kind} {key} = {table + '.' if table else ''}{dd} (edit {e_oid}"
                          + (f", label {l_oid})" if l_oid else ", hidden)"))
    pt.set_attr(fx.rec_name, fx.counter, next_oid)


def add_interconnect(pt: Patch, fx: FormCtx, members: list) -> None:
    """New form interconnect members: DSTMPL details + FDADSTemplateExtension items."""
    form, ctx = fx.form, fx.ctx
    n_ds, n_ext = f"DSTMPL/{form}.xml", pt.fda_name(f"8.{form}.0.272.0")
    if n_ds not in pt.files or n_ext not in pt.files:
        raise BuildError(f"{form}: no form interconnect to extend (data structure or mapping record missing)")
    ds = pt.files[n_ds]
    root = parse_xml(ds)
    if root.get("TemplateType") != "FORM":
        raise BuildError(f"{form}: interconnect members can only be added to a FORM data structure")
    details = [d for d in root.iter() if local(d.tag) == "DSTemplateDetail"]
    names = {d.get("FieldName") for d in details}
    next_item = int(root.get("NextItemID") or len(details) + 1)
    seq = max((int(d.get("DisplaySequence", 0)) for d in details), default=-1)
    total = int(root.get("LengthInVersData", 0))
    det, ext = [], []
    for m in members:
        if not isinstance(m, dict) or not m.get("dd"):
            raise BuildError(f"{form}: every interconnect member needs dd")
        alias = str(m["dd"]).upper()
        d = common.dd_item(pt.specs, alias, f"{form} interconnect {alias}")
        typ = d["type"]
        if typ not in FI_PREFIX:
            raise BuildError(f"{form} interconnect {alias}: data type {typ} is not supported (String, Char, "
                             "MathNumeric, JDEDate)")
        size = int(m.get("size") or d["length"] or default_size(typ))
        field = str(m.get("field") or FI_PREFIX[typ] + (d["c_name"] or alias))
        where = f"{form} interconnect {field}"
        if T.type_from_field(field) != typ:
            raise BuildError(f"{where}: the member name must start with {FI_PREFIX[typ]} ({typ})")
        if field in names:
            raise BuildError(f"{where}: member already exists")
        if m.get("bc"):
            t, _, al = str(m["bc"]).upper().partition(".")
            if (t, al) not in fx.cols or fx.view_of.get((t, al)) != fx.view:
                raise BuildError(f"{where}: {m['bc']} is not a column of the form view {fx.view}")
            to = f'<DSOBJBSTableColumn szView="{fx.view}">{dbref(t, al)}</DSOBJBSTableColumn>'
        else:
            to = "<DSOBJUndefined/>"
        item, seq = next_item, seq + 1
        next_item += 1
        ln = 2 * (size + 1) if typ == T.STRING else FI_LEN[typ]
        total += ln
        det.append(f'<DSTemplateDetail ItemID="{item}" DisplaySequence="{seq}" CopyWord="INANDOUT" DDAlias="{alias}" '
                   f'FieldName="{field}" LengthInVersData="{ln}"/>')
        ext.append(f'<DSItem itemId="{item}"' + (f' displaySeq="{seq}"' if seq else "")
                   + f' copyWord="INANDOUT" dictionaryId="{alias}" dataItem="{field}"><DsObjFrom>'
                   f'<DSOBJMember szTmplName="{form}" idItem="{item}"/></DsObjFrom><DsObjTo>{to}</DsObjTo></DSItem>')
        names.add(field)
        ctx["fi"][field] = (item, typ)
        pt.summary.append(f"{form}: interconnect member {item} {field} ({alias} {typ}({size}))"
                          + (f" = BC {m['bc']}" if m.get("bc") else ""))
    if "</DSTemplateDetails>" not in ds:
        raise BuildError(f"{form}: unexpected data structure layout")
    pt.put(n_ds, ds.replace("</DSTemplateDetails>", "".join(det) + "</DSTemplateDetails>"))
    pt.set_attr(n_ds, "NextItemID", next_item)
    if 'LengthInVersData="' in pt.files[n_ds].split("<DSTemplateDetails>")[0]:
        pt.set_attr(n_ds, "LengthInVersData", total)
    if "</FDADSTemplateExtension>" not in pt.files[n_ext]:
        raise BuildError(f"{form}: unexpected interconnect mapping layout")
    pt.put(n_ext, pt.files[n_ext].replace("</FDADSTemplateExtension>", "".join(ext) + "</FDADSTemplateExtension>"))


def event_spec(pt: Patch, form: str, oid: int, eid: int, body: str, where: str) -> tuple[str, bool]:
    """(GBRSPEC name, existed) of a form or control event; a missing event is created with body."""
    link = f"GBRLINK/1.{pt.app}..{form}.{oid}.{eid}.xml"
    if link in pt.files:
        key = re.search(r'EventSpecKey="([^"]+)"', pt.files[link]).group(1)
        return f"GBRSPEC/{key}.xml", True
    spec = None
    for n, x in gbr_files(pt.app, form, oid, eid, body).items():
        pt.put(n, x)
        if n.startswith("GBRSPEC/"):
            spec = n
    pt.summary.append(f"{where}: new event")
    return spec, False


def add_variables(pt: Patch, fx: FormCtx, variables: list) -> None:
    """Form variables in the form's event 65535 spec (created when missing); ids continue after the highest."""
    form, ctx = fx.form, fx.ctx
    spec, _ = event_spec(pt, form, 0, 65535, "", f"{form} variables")
    ids = [int(x) for x in re.findall(r'<DSOBJVariable idVariable="(\d+)"', pt.files[spec])]
    next_id = max(ids + [int(re.search(r'idVariable="(\d+)"', x).group(1)) for x, _ in ctx["va"].values()],
                  default=99)
    decl = []
    for v in variables:
        if not isinstance(v, dict):
            raise BuildError(f"{form}: every variable must be an object")
        if str(v.get("name")) in ctx["va"]:
            raise BuildError(f"{form}: form variable {v.get('name')} already exists")
        next_id += 1
        name, x, typ = er.variable_xml(next_id, dict(v, dd=str(v.get("dd") or "").upper()), 8, "frm_", form,
                                       pt.specs)
        ctx["va"][name] = (x, typ)
        decl.append(f"<GBRVAR szVariableName={qa(name)}>{x}</GBRVAR>")
        pt.summary.append(f"{form}: variable {name} ({str(v['dd']).upper()} {typ}) = id {next_id}")
    xml = pt.files[spec]
    if "</GBRSPEC>" not in xml:     # an empty spec written as <GBRSPEC .../>
        xml = re.sub(r"/>\s*$", "></GBRSPEC>", xml)
    pt.put(spec, xml.replace("</GBRSPEC>", "".join(decl) + "</GBRSPEC>"))


def patch_er(pt: Patch, fx: FormCtx, edits: list, names: dict) -> None:
    form, ctx = fx.form, fx.ctx
    for ed in edits:
        if not isinstance(ed, dict) or not ed.get("event"):
            raise BuildError(f"{form}: every er edit needs an event")
        obj, ev = ed.get("object"), ed["event"]
        if obj is None:
            oid, events = 0, FORM_EVENTS
        else:
            kind, _, ref = str(obj).partition(" ")
            if obj == "Grid" and fx.grid_oid:
                kind, oid = "Grid", fx.grid_oid
            elif kind in ("FC", "GC", "HC", "PB") and ref in ctx[kind.lower()]:
                oid = ctx[kind.lower()][ref][0]
            elif kind == "TP" and ref in ctx["tp"]:
                oid = ctx["tp"][ref]
            else:
                known = {k: sorted(ctx[k.lower()]) for k in ("FC", "GC", "HC", "PB", "TP")}
                raise BuildError(f"{form}: unknown object {obj} (known: {known}; or Grid / null for the form)")
            events = (TOGGLE_EVENTS if kind == "FC" and ref in fx.toggles else
                      COMBO_EVENTS if kind == "FC" and ref in fx.combos else
                      {**CONTROL_EVENTS["Grid"], **TREE_EVENTS} if kind == "Grid" and fx.pc else CONTROL_EVENTS[kind])
        if ev not in events:
            raise BuildError(f"{form} {obj or 'form'}: unsupported event {ev}; supported: {', '.join(events)}")
        where = f"{form} {obj or 'form'} {ev}"
        link = f"GBRLINK/1.{pt.app}..{form}.{oid}.{events[ev]}.xml"
        if "match" in ed and link not in pt.files:
            raise BuildError(f"{where}: no event rules to match")
        spec, existed = event_spec(pt, form, oid, events[ev], GBR_HEAD, where)
        if existed and "er" in ed and "match" not in ed:
            raise BuildError(f"{where}: the event already has event rules - use append, prepend or match")
        ectx = dict(ctx, va={**ctx["va"], **er.gbr_vars(pt.files[spec])})
        xml, what = er_splice(pt.files[spec], ed, ectx, where, names)
        pt.put(spec, xml)
        pt.summary.append(f"{where}: {what}")
        for k in ("match", "prepend", "append", "er"):
            if isinstance(ed.get(k), list):
                pt.warnings += [f"{where}: {w}" for w in er.grid_lint(ed[k])]


@api.register("appl_patch", "change an existing application: source_par_b64, texts, forms {form: {variables, "
                            "filters, fields, interconnect, columns, er edits}}", HELP)
def patch(defn: dict, specs) -> api.BuildResult:
    from ..read import names_of
    specs = lookup.with_new_objects(specs, defn)
    p = common.source_par(defn)
    if p.type != "APPL":
        raise BuildError(f"source_par_b64 is a {p.type or 'unknown'} PAR, not an interactive application (APPL)")
    pt = Patch(p, specs, defn)
    po_name = pt.app_el.get("ProcessingOptionTemplate")
    if po_name:
        try:
            pt.po = po_operands(specs, po_name)
        except BuildError as e:
            pt.warnings.append(f"PO operands unavailable: {e}")
    for tid, value in (defn.get("texts") or {}).items():
        n = f"FDATEXT/{pt.app}.{tid}.  .xml"
        if n not in pt.files:
            raise BuildError(f"text {tid}: no text record")
        old = pt.text(tid)
        pt.put(n, re.sub(r">[^<]*</FDAText>", lambda _m: f">{escape(str(value))}</FDAText>", pt.files[n]))
        pt.summary.append(f"text {tid}: {old!r} -> {value!r}")
    forms = {str(f).upper(): fp for f, fp in (defn.get("forms") or {}).items()}
    known = {"variables", "filters", "fields", "interconnect", "columns", "er"}
    for form, fp in forms.items():
        if not isinstance(fp, dict) or set(fp) - known:
            raise BuildError(f"forms.{form}: an object with {', '.join(sorted(known))}"
                             + (f" (unknown: {', '.join(sorted(set(fp) - known))})" if isinstance(fp, dict) else ""))
    fxs = {}
    for form in forms:
        fxs[form] = FormCtx(pt, form)
        fxs[form].build()
    for form, fp in forms.items():      # first, so Call Form in any form of the patch sees the new members
        if fp.get("interconnect"):
            add_interconnect(pt, fxs[form], fp["interconnect"])
    names = names_of(p)
    for form, fp in forms.items():
        fx = fxs[form]
        if fp.get("variables"):
            add_variables(pt, fx, fp["variables"])
        if fp.get("filters"):
            add_edits(pt, fx, fp["filters"], filt=True)
        if fp.get("fields"):
            add_edits(pt, fx, fp["fields"], filt=False)
        if fp.get("columns"):
            add_columns(pt, fx, fp["columns"])
        if fp.get("er"):
            patch_er(pt, fx, fp["er"], names)
    app_rec = pt.fda_name("1..0.0.0")
    if pt.next_tid != int(pt.app_el.get("NextTextId") or 2000):
        pt.set_attr(app_rec, "NextTextId", pt.next_tid)
    if not pt.changed and not pt.added:
        raise BuildError("the patch changes nothing")
    order = pt.names + sorted(pt.added)
    data = {n: (pt.files[n].encode("utf-8") if n in pt.changed or n in pt.added else p.specs[n]) for n in order}
    par = p.rebuild(spec_entries(p, data, pt.changed | set(pt.added), order, pt.now.timetuple()[:6]))
    pt.summary.insert(0, f"{pt.app}: {len(pt.changed)} spec files changed, {len(pt.added)} added")
    return api.BuildResult("appl_patch", pt.app, "APPL", par, summary=pt.summary, warnings=pt.warnings)
