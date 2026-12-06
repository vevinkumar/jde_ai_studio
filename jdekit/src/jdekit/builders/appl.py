"""Interactive application (APPL) generator: a new application with one or more forms ("appl").

specs.zip of an application (keys after FDASPEC/<app>.):
  1..0.0.0                       FDAApplication (TextId 2000 = description, NextTextId, ProcessingOptionTemplate)
  2.<form>.0.0.0                 FDAForm (FormType, BusinessViewName, FormTitleId, NextObjectId, CGStyle)
  17.<subform>.0.0.0             FDASubForm (instead of record 2 for an S... subform)
  3.<form>.<n>.0.0               controls (hyper control, edit / check box / radio / combo controls, statics, grid,
                                 tab control, push buttons, subform proxies, group box, text variables)
  5.<form>.<grid>.0.<seq>        FDAColumn grid columns
  8.<form>.0.272.0               form interconnect mapping (FDADSTemplateExtension)
  8.<parent>.0.32771.<proxy>     parent -> subform interconnect mapping
  9.<form>.<hyper>.0.<seq>       FDAHyperItem (standard buttons, form and row exits)
  13 / 14                        FDATabPage / FDATabPageChild
FDATEXT/<app>.<TextId>.  .xml    texts (from 2000)
DSTMPL/<form>.xml                form interconnect (FORM) or subform (SUBFORM) data structure
GBRLINK/1.<app>..<form>.<object>.<event>.xml -> GBRSPEC/<guid>.xml   event rules
SVRHDR/<app>.xml, SVRDTL/<app>.<form>.xml                            application / form headers
The PAR carries F9860, F9861 and F9865 (one row per form) besides specs.zip.
"""
from __future__ import annotations

import re
import uuid
import zlib
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from .. import er
from .. import lookup
from ..errors import BuildError
from ..events import COMBO_EVENTS, CONTROL_EVENTS, FORM_EVENTS, TOGGLE_EVENTS, TREE_EVENTS
from ..par import (GBR_HEAD, NS_ATTRS, ROW_DECL, XML_DECL, Entry, Stamp, attrs, clock, f9861_row, manifest_xml, qa,
                   set_col, specs_zip, stamp_from, zip_bytes)
from . import common

# --- object librarian rows of an application ---------------------------------------------------------------------
F9860_APPL = (
    f"{ROW_DECL}<table name=\"F9860\"><row>"
    '<col name="SIOBNM">          </col><col name="SIMD">' + " " * 60 + '</col><col name="SISY">    </col>'
    '<col name="SISYR">    </col><col name="SIFUNO">APPL</col><col name="SIFUNU">   </col><col name="SIPFX">  </col>'
    '<col name="SISRCLNG">C  </col><col name="SIANSIF">W</col><col name="SICATO">    </col><col name="SICLDF"> </col>'
    '<col name="SICPYD">N</col><col name="SIOMIT"> </col><col name="SIOPDF">N</col><col name="SIAPPLID">0</col>'
    '<col name="SICURTYP">  </col><col name="SIBFLOCN"> </col><col name="SIGBOPTN"> </col>'
    '<col name="SIGTFILE">          </col><col name="SIGTTYPE">          </col><col name="SIGTFFU1">0         </col>'
    '<col name="SIJDETEXT"> </col><col name="SIPROPID">0</col><col name="SIMID1">          </col>'
    '<col name="SIBASE">          </col><col name="SIPARDLL">          </col><col name="SIPAROBN">          </col>'
    '<col name="SIPKGCOL">    </col><col name="SIOLCD01">    </col><col name="SIOLCD02">    </col>'
    '<col name="SIOLCD03">    </col><col name="SIOLCD04">    </col><col name="SIOLCD05">    </col>'
    '<col name="SIPID">P98220W</col><col name="SIUSER"></col><col name="SIJOBN"></col>'
    '<col name="SIUPMJ">0</col><col name="SIUPMT">0</col></row></table>'
)
F9865_COLS = ("SWFMNM", "SWFMID", "SWMD", "SWFMPT", "SWRLS", "SWENTRYPT", "SWSY", "SWFUNO", "SWOBNM", "SWAPPLID",
              "SWHELPID1", "SWHFNAME", "SWJDEVERS", "SWMRGMOD", "SWMRGOPT", "SWFMC1", "SWFMC2", "SWFMC3", "SWFMC4",
              "SWFMC5", "SWUSER", "SWPID", "SWJOBN", "SWUPMJ", "SWUPMT")
FI_LEN = {T.CHAR: 2, T.DATE: 6, T.MATH: 49}      # DSTMPL LengthInVersData of form members; String 2 * (size + 1)
ROW_H = 14                                        # header row pitch


class FormType:
    def __init__(self, ftype, fmpt, grid, cg, gws, gcg, file_style, buttons, allowed):
        self.ftype, self.fmpt, self.grid, self.cg, self.gws, self.gcg = ftype, fmpt, grid, cg, gws, gcg
        self.file_style, self.buttons, self.allowed = file_style, buttons, allowed


# FDAForm FormType, F9865 SWFMPT, has a grid, form CGStyle, grid WinStyleFlag (0x50030000 | GCS_*), grid CGStyle,
# StyleFlags of the File menu header item (None = no hyper control), default and allowed buttons
TYPES = {
    "find_browse": FormType("FIND_BROWSE", "BR", True, 0, 1342373912, 0, 2081, ["Select", "Find", "Close"],
                            ["Select", "Find", "Add", "Copy", "Delete", "Close"]),
    "search_select": FormType("SEARCH_SELECT", "SS", True, 0, 1342373912, 0, 2081, ["Select", "Find", "Close"],
                              ["Select", "Find", "Close"]),
    "headerless_detail": FormType("HEADERLESS_DETAIL", "LD", True, 5, 1342373954, 0, 2081,
                                  ["OK", "Find", "Delete", "Cancel"], ["OK", "Find", "Add", "Copy", "Delete", "Cancel"]),
    "header_detail": FormType("HEADER_DETAIL", "HD", True, 0, 1342373894, 1, 33, ["OK", "Delete", "Cancel"],
                              ["OK", "Find", "Delete", "Cancel"]),
    "fix_inspect": FormType("FIX_INSPECT", "FI", False, 0, 0, 0, 1, ["OK", "Cancel"], ["OK", "Cancel"]),
    "message": FormType("MESSAGE_FORM", "MB", False, 15, 0, 0, None, [], []),
    "power_browse": FormType("POWER_BROWSE", "PB", True, 5, 1342373912, 0, 2081, ["Select", "Find", "Close"],
                             ["Select", "Find", "Close"]),
    # FDASubForm StateFlags absent = embedded browse subform
    "browse_subform": FormType("SUBFORM", "RB", True, 0, 1342373912, 0, None, [], []),
    # power edit form: CGStyle 5 with a business view, else 15
    "power_edit": FormType("POWER_EDIT", "PE", False, 5, 0, 0, 2081, ["OK", "Cancel"], ["OK", "Cancel"]),
    # StateFlags 0x60 = reusable (0x20) | edit (0x40) subform
    "edit_subform": FormType("SUBFORM", "RE", True, 0, 1342242816, 0, None, [], []),
    # embedded subform with header fields over its view; event rules load and save the record
    "header_subform": FormType("SUBFORM", "RB", False, 0, 0, 0, None, [], []),
    # grid ControlType PC (WindowItemId 967); grid CGStyle 4 (no empty rows) plus the tree bits of tree_options
    "parent_child": FormType("PARENT_CHILD_BROWSE", "PC", True, 0, 1342373900, 4, 2081, ["Select", "Find", "Close"],
                             ["Select", "Find", "Add", "Copy", "Delete", "Close"]),
}
SUBFORM_TYPES = ("browse_subform", "edit_subform", "header_subform")
# Standard hyper items: name -> (CommandId, StyleFlags without 0x20, BitmapIndex, label as summary_text shows it).
# StyleFlags gets 0x20 on forms with a grid. CommandId 200 = the "&File" menu header, not addressable.
BUTTONS = {"Select": (1, 0x100C10, 0, "&Select"), "OK": (1, 0x100C10, 0, "&OK"), "Find": (953, 0x100C00, 2, "F&ind"),
           "Add": (950, 0x100C00, -1, "&Add"), "Copy": (951, 0x100C00, -1, "Cop&y"),
           "Delete": (952, 0x100C10, 3, "&Delete"), "Close": (2, 0x100C02, 6, "&Close"),
           "Cancel": (2, 0x100C02, 6, "&Cancel")}
FORM_OPTIONS = {"no_update_header": 1, "no_update_detail": 2, "no_fetch_header": 4, "no_fetch_detail": 8,
                "end_on_add": 0x20}
GRID_OPTIONS = {"auto_find": 1, "auto_find_on_changes": 2, "no_empty_rows": 4, "no_page_at_a_time": 8,
                "clear_after_add": 0x10, "refresh_after_update": 0x20, "process_all_rows": 0x40}
GRID_STYLES = {"update": 2, "hide_qbe": 4, "hide_row_heads": 8, "hide_row_lines": 0x10, "multi_select": 0x40}
# hide grid in the tree control 0x80, disable drag/drop 0x10000, move 0x20000, copy 0x40000 are set unless the
# option is listed; show all details 0x80000 is set when listed
TREE_OPTIONS = {"show_grid": 0x80, "drag_drop": 0x10000, "move": 0x20000, "copy": 0x40000, "show_all_details": 0x80000}
DD_OPTIONS = {"no_edit_rule": 1, "no_default": 2, "no_next_number": 4, "no_case": 8, "no_format_rule": 0x10,
              "no_visual_assist": 0x20}
PUSH_BEHAVIORS = ("OK", "CANCEL", "ADD", "COPY", "DELETE", "YES", "NO", "FIND", "CLEAR", "SAVE", "SELECT", "CUSTOM")
FORM_KEYS = {"type", "name", "title", "view", "grid_view", "buttons", "add_button", "exits", "filters", "fields",
             "tabs", "columns", "text", "push_buttons", "subforms", "interconnect", "variables", "events",
             "object_events", "options", "grid_options", "grid_style", "tree_options", "text_variables",
             "grid_height"}

HELP = """Kind "appl": a new interactive application (OMW type APPL) with one or more forms.

Definition:
  "name"          P + up to 9 characters, e.g. P55DEMO1
  "description"   max 60 characters
  "po_template"   processing option template T... (ER reads its members as PO <member>)
  "call_targets"  {"W55DEMO2A": [interconnect members]} forms of other applications called with Call Form whose
                  interconnect is not in the system yet (others: the form's data structure layout)
  "forms"         [form, ...]; the first form is the entry point and cannot be a subform
""" + common.COMMON_KEYS + """
Form types ("type"):
  find_browse      filters + a browse grid over "view"
  search_select    same as find_browse; called modally, Select returns values through FI members
  headerless_detail filters + an editable grid over "view"
  header_detail    header "fields" over "view" + an editable grid over "grid_view"; the grid view must hold the
                   key columns of the view's primary table. New grid rows need the header key set in
                   "Grid": {"add_grid_rec_to_db_before": ["BC F55DEMO2.MCU = FC MCU"]}
  fix_inspect      "fields" (and "tabs") over "view"; the record is fetched by the interconnect members mapped
                   to key columns ("bc"): found = update, else add; OK writes it
  message          "text" lines + "push_buttons" with behaviors (YES, NO, OK, CANCEL ...)
  power_browse     find_browse that hosts "subforms"
  power_edit       OK / Cancel host of "subforms"; "view" optional
  browse_subform   S... subform: filters + a browse grid + push_buttons (FIND ...)
  edit_subform     reusable S... subform: filters + an editable grid + push_buttons (FIND, SAVE, DELETE ...)
  header_subform   S... subform with header "fields" over "view" + push_buttons; ER loads / saves the record
  parent_child     find_browse whose grid is a tree (FC Parent/Child): one column with "tree": true holds the node
                   text; child nodes are inserted by ER on the Grid event tree_node_is_expanding

Form keys:
  "name" (W... or S... for subforms, max 10 characters), "title" (max 60), "view", "grid_view"
  "buttons"       standard hyper items Select, OK, Find, Add, Copy, Delete, Close, Cancel (default per type)
  "exits"         [{"name": "Lines", "label": "&Lines", "row": true}] form / row exits (ER: HC <name>)
  "filters"       [{"name": "Company", "table": "F55DEMO1", "dd": "CO", "label": "Company", "compare": "EQ",
                    "visual_assist": "<search form>", "desc": {"name": "CompanyName", "dd": "NAME"}}]
  "fields"        [{"table": "F55DEMO1", "dd": "MCU", "name": "MCU", "label": "Business Unit", "required": true,
                    "hidden": false, "width": 90, "desc": {...}}]   no "table" = non-database field (typed from
                  the data dictionary); "dd_options" (fields, filters, columns): no_edit_rule, no_default,
                  no_next_number, no_case, no_format_rule, no_visual_assist
        "control": "edit" (default), "udc" (same as edit), "checkbox" (fields; "values": ["Y", "N"] = checked,
                  unchecked), "radio" ("options": [{"label": "One", "value": "1", "name": "ChoiceOne"}]; on a
                  filter an option without value is the "All" button), "combo" (fields; "udc": "00/DT" fills it
                  from a UDC table, else ER Add Item(FC x, key, description, <Null>); "sorted": false).
                  Check boxes and radio buttons have the event button_clicked, combo boxes selection_changed.
  "tabs"          [{"title": "General", "fields": [...]}] tab pages below the fields (fix_inspect, header_detail)
  "columns"       [{"table": "F55DEMO1", "dd": "MCU", "title": "Business\\nUnit", "name": "BusinessUnit",
                    "input": true, "hidden": false, "width": 12}]; no table = non-database column (needs a title or
                  name); "control": "edit", "checkbox" ("values"), "combo", "hyperlink" (GC column_clicked runs on a
                  click), "icon" (GC cell_display_changed runs per row); "tree": true on a parent_child form
  "tree_options"  ["show_grid", "drag_drop", "move", "copy", "show_all_details"] (parent_child)
  "options"       ["no_update_header", "no_update_detail", "no_fetch_header", "no_fetch_detail", "end_on_add"]
  "grid_options"  ["auto_find", "auto_find_on_changes", "no_empty_rows", "no_page_at_a_time", "clear_after_add",
                   "refresh_after_update", "process_all_rows"]
  "grid_style"    ["update", "hide_qbe", "hide_row_heads", "hide_row_lines", "multi_select"]
  "text", "push_buttons": [{"name": "Yes", "label": "&Yes", "behavior": "YES"}] (message form, subforms)
  "subforms"      [{"name": "Lines", "form": "S55DEMO1A", "height": 150, "map": ["VA frm_MCU -> szMCU"]}]
                  subform proxies (ER: FC <name>); map = parent operand ->|<-|<> subform member
  "interconnect"  [{"field": "szMCU", "dd": "MCU", "size": 12, "bc": "F55DEMO1.MCU"}] form data structure
                  (prefix sz String + size, c Char, mn MathNumeric, jd Date); ER: FI <field>
  "variables"     [{"name": "frm_MCU", "dd": "MCU"}] form variables (ER: VA frm_MCU)
  "text_variables" {"SaveMsg": "Do you want to save?"} (ER: TV SaveMsg)
  "events"        {"<form event>": [ER lines]}: """ + ", ".join(FORM_EVENTS) + """
                  media_object_header / media_object_detail hold
                  "Media Object Structures(GT55DEMO1, <MedObj Setup>, <MedObj Setup>, GC BusinessUnit)"
  "object_events" {"FC <control>": {...}, "GC <column>": {...}, "HC <button or exit>": {...},
                   "PB <push button>": {...}, "TP <tab page title>": {...}, "Grid": {...}}
        FC: """ + ", ".join(CONTROL_EVENTS["FC"]) + """
        GC: """ + ", ".join(CONTROL_EVENTS["GC"]) + """
        HC / PB: button_clicked, post_button_clicked     TP: """ + ", ".join(CONTROL_EVENTS["TP"]) + """
        Grid: """ + ", ".join(CONTROL_EVENTS["Grid"]) + """
        Grid of a parent_child form also: """ + ", ".join(TREE_EVENTS) + """

Event rules: the lines of the report generator (If / While / assignments / expressions / Table I/O / business
function calls / system functions) plus the application operands FC <control>, GC <column>, GB <column> (grid
buffer), QC <column> (QBE cell), FI <member>, TV <text variable>, VA frm_<name>, PO <member>, BC <table>.<dd>
(columns of the form's views; assignable), SV / CO / SL, and the statements
  Press Button(HC Find)   Press Button(PB Yes)   Suppress Default Visual Assist Form
  Call Form(P55DEMO1, W55DEMO1B) GC BusinessUnit -> szMCU, VA frm_x <- szName
  Notify Child(FC Lines)   Trigger Default Child Action(FC Lines, <Subform Find>)   Hide Subform / Show Subform
  Notify Parent / Update Parent (subforms)
  Get Grid Row(FC Grid, VA frm_Row)   Insert Grid Buffer Row(FC Grid, <After Last Row>, <Yes>, <No>, <Yes>, <Yes>,
  <Yes>)   Disable Control(FC MCU)   Set Control Error(FC MCU, "0002")   Add Item(FC Shade, "R", "Red", <Null>)
Grid rows are numbered from 1; read the current row's values as GC <column> (GB only after Copy Grid Row To
Grid Buffer).

Example:
  {"name": "P55DEMO1", "description": "Demo Rows", "po_template": "T55DEMO1",
   "forms": [
    {"type": "find_browse", "name": "W55DEMO1A", "title": "Work With Demo Rows", "view": "V55DEMO1",
     "buttons": ["Select", "Find", "Add", "Close"],
     "filters": [{"name": "Company", "table": "F55DEMO1", "dd": "CO", "label": "Company"}],
     "columns": [{"table": "F55DEMO1", "dd": "MCU", "title": "Business\\nUnit", "name": "BusinessUnit"},
                 {"table": "F55DEMO1", "dd": "DL01", "name": "Description"}],
     "events": {"post_dialog_is_initialized": ["Press Button(HC Find)"]},
     "object_events": {"HC Select": {"button_clicked": ["Call Form(P55DEMO1, W55DEMO1B) GC BusinessUnit -> szMCU"]}}},
    {"type": "fix_inspect", "name": "W55DEMO1B", "title": "Demo Row Revisions", "view": "V55DEMO1",
     "fields": [{"table": "F55DEMO1", "dd": "MCU", "label": "Business Unit", "required": true},
                {"table": "F55DEMO1", "dd": "DL01", "label": "Description"}],
     "interconnect": [{"field": "szMCU", "dd": "MCU", "size": 12, "bc": "F55DEMO1.MCU"}]}]}
"""


# --- helpers ----------------------------------------------------------------------------------------------------
def obj_name(text: str) -> str:
    """ER name of a control or column: the text without non-word characters."""
    return re.sub(r"\W", "", text)


def dbref(table: str | None, dd: str) -> str:
    return f"<et:Dbref {attrs([('szTable', table), ('szDict', dd)])}/>"


def flags(names, table: dict, what: str) -> int:
    if not isinstance(names, list):
        raise BuildError(f"{what}: expected a list of names ({', '.join(table)})")
    bad = [n for n in names if n not in table]
    if bad:
        raise BuildError(f"unknown {what} {', '.join(map(str, bad))}; known: {', '.join(table)}")
    v = 0
    for n in names:
        v |= table[n]
    return v


def default_size(typ: str | None) -> int:
    """Display size used when a layout gives no length."""
    return {T.CHAR: 1, T.DATE: 6, T.MATH: 15, T.INT: 11, T.ID: 11, T.UTIME: 26}.get(typ, 10)


def fi_length(typ: str, size: int | None) -> int:
    """LengthInVersData of a form / subform data structure member."""
    return 2 * (size + 1) if typ == T.STRING else FI_LEN[typ]


def fda_xml(app: str, body: str) -> str:
    return f'{XML_DECL}<FDA ApplicationName="{app}" {NS_ATTRS}><FDARecord>{body}</FDARecord></FDA>'


def fdatext_xml(app: str, tid: int, text: str) -> str:
    return f'{XML_DECL}<FDAText ApplicationName="{app}" TextId="{tid}" {NS_ATTRS}>{escape(text)}</FDAText>'


def gbr_files(app: str, form: str, link_obj: int | None, event: int, body: str) -> dict[str, str]:
    """{GBRSPEC name: xml, GBRLINK name: xml} of a new form or control event (fresh event spec key)."""
    g = str(uuid.uuid4())
    return {
        f"GBRSPEC/{g}.xml": f'{XML_DECL}<GBRSPEC szEventSpecKey="{g}" {NS_ATTRS}>{body}</GBRSPEC>',
        f"GBRLINK/1.{app}..{form}.{link_obj or 0}.{event}.xml": (
            f'{XML_DECL}<GBRLink ProductType="FDA" ApplicationID="{app}" FormOrSectionID="{form}" '
            + (f'ObjectID="{link_obj}" ' if link_obj else "") + f'EventID="{event}" EventSpecKey="{g}" {NS_ATTRS}/>')}


def call_form_xml(t_app: str, t_form: str, version: str | None, members: dict, maps: list, ctx: dict,
                  line: str) -> str:
    """GBRFI: parameters by item id of the target form's interconnect ({member: (item, type)})."""
    if version not in (None, "Undefined"):
        raise BuildError(f"ER: Call Form supports only the version Undefined: {line}")
    params = []
    for opnd, op, alias in maps:
        if alias not in members:
            raise BuildError(f"ER: Call Form {t_form} has no member {alias} "
                             f"(members: {', '.join(members) or 'none'}): {line}")
        item, mtype = members[alias][:2]
        if op != "->" and opnd.startswith(('"', "SV ", "CO ", "SL ", "<")):
            raise BuildError(f"ER: {opnd} can only be passed in (->): {line}")
        x, otyp = er.operand(opnd, ctx)
        if otyp and otyp != mtype:
            er.warn(ctx, f"ER maps {otyp} {opnd} to {mtype} {t_form}.{alias}: {line}")
        cw = {"->": "IN", "<-": "OUT", "<>": "INANDOUT"}[op]
        params.append((item, f'<ERPARAM idItem="{item}" idType={qa(mtype)} wCopyWord="{cw}">{x}</ERPARAM>'))
    return (f'<GBRFI versionDesc="Undefined" applicationName="{t_app}" tmplName="{t_form}" formName="{t_form}">'
            + "".join(p for _, p in sorted(params)) + "</GBRFI>")


def po_operands(specs, name: str | None) -> dict | None:
    """{"name", "items": {member: (item id, type)}} of a processing option template (PO operands)."""
    if not name:
        return None
    name = lookup.check_name("po", name, "T55DEMO1")
    ds = lookup.ds_layout(specs, name)
    return {"name": name, "items": {m["name"]: (m["item_id"], m["type"]) for m in ds.members}}


def help_id(app: str, form: str) -> str:
    """F9865 SWHELPID1: a stable 10-digit number per form."""
    return str(1_000_000_000 + zlib.crc32(f"{app}.{form}".encode()) % 3_000_000_000)


def f9865_xml(app: str, forms: list[tuple[str, str, str]], sy: str, st: Stamp) -> str:
    rows = []
    for i, (form, title, fmpt) in enumerate(forms):
        vals = {"SWFMNM": form, "SWFMID": "0", "SWMD": title, "SWFMPT": fmpt, "SWENTRYPT": "1" if i == 0 else "0",
                "SWSY": sy.ljust(4), "SWOBNM": app, "SWAPPLID": "0", "SWHELPID1": help_id(app, form),
                "SWHFNAME": sy.ljust(4), "SWUSER": st.user, "SWPID": "P98220W", "SWJOBN": st.workstation,
                "SWUPMJ": st.jd, "SWUPMT": st.tm}
        rows.append("<row>" + "".join(f'<col name="{c}">{escape(vals.get(c, ""))}</col>' for c in F9865_COLS)
                    + "</row>")
    return f"{ROW_DECL}<table name=\"F9865\">" + "".join(rows) + "</table>"


def f9860_appl(app: str, desc: str, sy: str, st: Stamp, po_template: str = "") -> str:
    x = F9860_APPL
    for c, v in (("SIOBNM", app), ("SIMD", desc), ("SISY", sy), ("SISYR", sy), ("SIUSER", st.user),
                 ("SIJOBN", st.workstation), ("SIUPMJ", st.jd), ("SIUPMT", st.tm), ("SIMID1", po_template)):
        x = set_col(x, c, v)
    return x


def f9861_appl(app: str, st: Stamp) -> str:
    return f9861_row(app, st).replace(">P98220<", ">P98220W<")


# --- the generator -----------------------------------------------------------------------------------------------
class App:
    """State of one application build: spec files, texts (text ids are application-wide), subforms."""

    def __init__(self, defn: dict, specs, now):
        self.defn, self.specs, self.now = defn, specs, now
        self.name = lookup.check_name("appl", defn.get("name"), "P55DEMO1")
        self.files: dict[str, str] = {}
        self.texts: dict[int, str] = {}
        self.next_tid = 2000
        self.warnings: list[str] = []
        self.po = po_operands(specs, defn.get("po_template"))
        self.subforms: dict[str, tuple[int, dict]] = {}   # built subform -> (height, interconnect members)
        self.reusable: set[str] = set()                    # edit subforms: proxied by a SUBFORMPROXYALIAS
        self.form_defs: dict[str, dict] = {}

    def tid(self, text: str | None) -> int:
        t = self.next_tid
        self.next_tid += 1
        if text is not None:
            self.texts[t] = str(text)
        return t

    def fda(self, key: str, body: str) -> None:
        name = f"FDASPEC/{self.name}.{key}.xml"
        if name in self.files:
            raise BuildError(f"{self.name}: spec record {key} written twice")
        self.files[name] = fda_xml(self.name, body)

    def dd(self, alias: str, where: str) -> dict:
        return common.dd_item(self.specs, str(alias).upper(), where)

    def view_cols(self, view: str) -> dict:
        return lookup.view_columns(self.specs, view)

    def col_type(self, cols: dict, key: tuple, where: str) -> tuple[str, int]:
        """(ER type, display size) of a view column; the data dictionary fills what the layout lacks."""
        typ, size = cols[key]
        if typ is None or not size:
            d = lookup.dd_info(self.specs, key[1])
            typ = typ or (d and d["type"])
            size = size or (d and d["length"])
        if typ is None:
            raise BuildError(f"{where}: type of {key[0]}.{key[1]} unknown (no layout type, no data dictionary item)")
        return typ, size or default_size(typ)

    def call_target(self, t_app: str, t_form: str) -> dict:
        """{member: (item, type)} of the interconnect of a called form."""
        if t_app == self.name:
            fd = self.form_defs.get(t_form)
            if fd is None:
                raise BuildError(f"Call Form: {t_app} has no form {t_form} in this definition")
            items = er.interconnect_items(fd.get("interconnect") or [], t_form)
            return {f: (i, t) for f, (i, t, _) in items.items()}
        targets = {str(k).upper(): v for k, v in (self.defn.get("call_targets") or {}).items()}
        if t_form in targets:
            items = er.interconnect_items(targets[t_form], f"call target {t_form}")
            return {f: (i, t) for f, (i, t, _) in items.items()}
        try:
            ds = lookup.ds_layout(self.specs, t_form)
        except BuildError:
            raise BuildError(f"Call Form {t_app} {t_form}: no interconnect layout - add \"call_targets\": "
                             f"{{\"{t_form}\": [members]}} or export the application's specs") from None
        return {m["name"]: (m["item_id"], m["type"]) for m in ds.members}


def _check_keys(fd: dict, where: str) -> None:
    bad = sorted(set(fd) - FORM_KEYS)
    if bad:
        raise BuildError(f"{where}: unknown key(s) {', '.join(bad)}")


def build_form(a: App, fd: dict, entry: bool) -> tuple[str, str, str]:
    """Write the spec records of one form; (form, title, F9865 form type)."""
    app = a.name
    if not isinstance(fd, dict):
        raise BuildError(f"{app}: every form must be an object")
    form, kind = str(fd.get("name") or "").upper(), fd.get("type", "find_browse")
    if kind not in TYPES:
        raise BuildError(f"{form}: unknown form type {kind}; known: {', '.join(TYPES)}")
    _check_keys(fd, form)
    ft = TYPES[kind]
    sub = kind in SUBFORM_TYPES
    if not re.fullmatch(r"S[0-9A-Z]{1,9}" if sub else r"W[0-9A-Z]{1,9}", form):
        raise BuildError(f"form name {form or '(none)'} must look like {'S55DEMO1A' if sub else 'W55DEMO1A'} "
                         "(at most 10 characters)")
    if sub and entry:
        raise BuildError(f"{form}: the first (entry) form cannot be a subform")
    title = common.text(fd, "title", form, 60)
    view = str(fd["view"]).upper() if fd.get("view") else None
    if kind not in ("message", "power_edit") and not view:
        raise BuildError(f"{form}: a {kind} form needs a business view (view)")
    if kind == "message" and view:
        raise BuildError(f"{form}: a message form has no business view")
    if kind == "header_detail" and not fd.get("grid_view"):
        raise BuildError(f"{form}: header_detail needs grid_view (the detail business view)")
    gview = (str(fd.get("grid_view") or view).upper()) if ft.grid else None
    hv = a.view_cols(view) if view else {}
    gv = (a.view_cols(gview) if gview != view else hv) if ft.grid else {}
    for key in ("filters", "fields", "tabs", "columns", "text", "push_buttons", "subforms"):
        ok = {"filters": kind in ("find_browse", "search_select", "headerless_detail", "power_browse", "parent_child",
                                  "browse_subform", "edit_subform"),
              "fields": kind in ("fix_inspect", "header_detail", "header_subform"),
              "tabs": kind in ("fix_inspect", "header_detail"),
              "columns": ft.grid, "text": kind == "message", "push_buttons": kind in ("message", *SUBFORM_TYPES),
              "subforms": kind in ("power_browse", "power_edit")}[key]
        if fd.get(key) and not ok:
            raise BuildError(f"{form}: {key} is not supported on a {kind} form")
    if ft.grid and not fd.get("columns"):
        raise BuildError(f"{form}: a {kind} form needs grid columns")
    pc = kind == "parent_child"
    n_tree = sum(bool(c.get("tree")) for c in fd.get("columns", []) if isinstance(c, dict))
    if pc and n_tree != 1:
        raise BuildError(f'{form}: a parent_child form needs exactly one column with "tree": true (the node text)')
    if not pc and (n_tree or "tree_options" in fd):
        raise BuildError(f"{form}: tree columns and tree_options are only valid on a parent_child form")

    filters = fd.get("filters", [])
    fields = fd.get("fields", [])
    tabs = fd.get("tabs", [])
    for t in tabs:
        if not isinstance(t, dict) or not t.get("title") or not isinstance(t.get("fields"), list):
            raise BuildError(f"{form}: every tab needs a title and fields")

    tid = a.tid
    form_tid = tid(title)
    oid = 19 if sub else 0          # subform object ids start at 20

    def new_oid() -> int:
        nonlocal oid
        oid += 1
        return oid

    tab = 0

    def next_tab() -> int:
        nonlocal tab
        tab += 1
        return tab

    grid_oid = new_oid() if ft.grid else None      # the grid is the first object (1, 20 on a subform)
    ctl: list[str] = []
    hc: dict[str, tuple[int, str]] = {}
    if ft.file_style is not None:
        hyper_oid = new_oid()
        ctl.append(f'<FDAHyperButtonControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="150" '
                   f'TopCoordinate="19" Width="74" Height="12" WinStyleFlag="1073963016" OverrideTextFlag="true" '
                   f'TextId="{tid("Menu")}" ObjectId="{hyper_oid}" WindowItemId="{5000 + hyper_oid}" '
                   'StandardFlags="917504" NextEvent="0"/>')
        btns = list(fd.get("buttons") or ft.buttons)
        if fd.get("add_button") and "Add" not in btns:
            btns.append("Add")
        bad = [b for b in btns if b not in ft.allowed]
        if bad:
            raise BuildError(f"{form}: buttons {', '.join(map(str, bad))} not available on a {kind} form "
                             f"(allowed: {', '.join(ft.allowed)})")
        if len(set(btns)) != len(btns):
            raise BuildError(f"{form}: duplicate buttons")
        btns.sort(key=list(BUTTONS).index)
        grid_bit = 0x20 if ft.grid or kind == "power_edit" else 0
        items = [("File", 200, ft.file_style, -1, None, 0)] + [
            (n, BUTTONS[n][0], BUTTONS[n][1] | grid_bit, BUTTONS[n][2], None, 0) for n in btns]
        # custom exits: a Form and a Row group, each headed by an item with StyleFlags 1 ("&Form" / "&Row");
        # every hyper item key has category 0, the group header sets the menu
        exits = fd.get("exits", [])
        for e in exits:
            if not isinstance(e, dict) or not re.fullmatch(r"\w+", str(e.get("name") or "")):
                raise BuildError(f"{form}: every exit needs a name (letters, digits, _)")
        for cat, header in ((0, "&Form"), (1, "&Row")):
            ex = [e for e in exits if int(bool(e.get("row"))) == cat]
            if ex:
                items.append(("", None, 1, -1, header, cat))
                items += [(e["name"], None, 1050624, -1, e.get("label", e["name"]), cat) for e in ex]
        for seq, (name, cmd, style, bmp, label, _cat) in enumerate(items, start=1):
            o = new_oid()
            if name and name != "File":
                if name in hc:
                    raise BuildError(f"{form}: duplicate button/exit {name}")
                hc[name] = (o, BUTTONS[name][3] if name in BUTTONS else label)
            custom = cmd is None or label is not None
            a.fda(f"9.{form}.{hyper_oid}.0.{seq}",
                  f'<FDAHyperItem FormName="{form}" HyperControlObjectId="{hyper_oid}" ItemSequence="{seq}" '
                  f'BitmapStrip="0"' + (f' CommandId="{cmd}"' if cmd is not None else "") + f' StyleFlags="{style}" '
                  f'ObjectId="{o}"' + (f' TextId="{tid(label)}"' if label is not None else "")
                  + f' BitmapIndex="{bmp}"' + (' Flags="14336"' if custom and name else "") + "/>")
    elif fd.get("buttons") or fd.get("exits"):
        raise BuildError(f"{form}: a {kind} form has no hyper buttons or exits")

    fc: dict[str, tuple[int, str]] = {}
    toggles: set[str] = set()        # FC names of check boxes and radio buttons
    combos: set[str] = set()         # FC names of combo boxes
    statics: list[str] = []
    group_id = 0

    def register(key: str, o: int, typ: str, where: str) -> None:
        if key in fc:
            raise BuildError(f"{where}: duplicate control name {key}")
        fc[key] = (o, typ)

    def label_static(f: dict, top: int, lbl_left: int, lbl_w: int, o: int, grp: str = "") -> str:
        lbl = f.get("label")
        return (f'<FDAControl FormName="{form}" TabOrderIndex="{{tab}}"{grp} LeftCoordinate="{lbl_left}" '
                f'TopCoordinate="{top}" Width="{lbl_w}" Height="11" WinStyleFlag="1342177280" '
                + (f'OverrideTextFlag="true" TextId="{tid(lbl)}" ' if lbl else f'TextId="{tid(None)}" ')
                + f'ObjectId="{o}" WindowItemId="{5000 + o}" StandardFlags="14336" '
                f'ControlType="STATIC"><et:Dbref szDict="{f["dd"]}"/></FDAControl>')

    def control_row(f: dict, top: int, filt: bool, lbl_left: int, lbl_w: int, edit_left: int,
                    cols: dict, vname: str | None) -> list[int]:
        """Edit control + label static + optional description static; their object ids."""
        nonlocal group_id
        if not isinstance(f, dict) or not f.get("dd"):
            raise BuildError(f"{form}: every {'filter' if filt else 'field'} needs dd (data dictionary alias)")
        f = dict(f, dd=str(f["dd"]).upper(), **({"table": str(f["table"]).upper()} if f.get("table") else {}))
        if filt and not f.get("name"):
            raise BuildError(f"{form}: every filter needs a name (ER: FC <name>)")
        name = str(f["name"] if filt else f.get("name", f["dd"]))
        where = f"{form} {'filter' if filt else 'field'} {name}"
        if f.get("table"):
            if (f["table"], f["dd"]) not in cols:
                raise BuildError(f"{where}: {f['table']}.{f['dd']} is not a column of {vname}")
            typ, size = a.col_type(cols, (f["table"], f["dd"]), where)
            ref = dbref(f["table"], f["dd"])
        elif filt:
            raise BuildError(f"{where}: a filter needs a table column")
        else:
            d = a.dd(f["dd"], where)
            typ, size, ref = d["type"], d["length"] or default_size(d["type"]), dbref(None, f["dd"])
        hidden = bool(f.get("hidden"))
        ctype = f.get("control", "edit")
        if ctype not in ("edit", "udc", "checkbox", "radio", "combo"):
            raise BuildError(f"{where}: control {ctype} unknown (edit, udc, checkbox, radio, combo)")
        if ctype in ("checkbox", "radio"):
            return toggle_row(f, ctype, top, filt, lbl_left, lbl_w, edit_left, typ, ref, name, where)
        if ctype == "combo":
            return combo_row(f, top, filt, lbl_left, lbl_w, edit_left, typ, size, ref, name, where)
        # StandardFlags 0x3800 = enabled in all modes, 0x80000000 = not a database item, 0x20000 = hidden
        sflags = (0x3800 | (0 if f.get("table") else 0x80000000)) | (0x20000 if hidden else 0) \
            | flags(f.get("dd_options", []), DD_OPTIONS, "dd_options")
        e_oid = new_oid()
        l_oid = None if hidden else new_oid()
        d = f.get("desc")
        if d is not None and (not isinstance(d, dict) or not d.get("name") or not d.get("dd")):
            raise BuildError(f'{where}: desc needs name and dd, e.g. {{"name": "CompanyName", "dd": "NAME"}}')
        d_oid = new_oid() if d else None
        width = f.get("width") or min(200, max(30, 8 * size + 9))
        # CGStyle 0x2000 = the control carries et:DdOverrides (a record with the bit and without the overrides
        # does not load); 4 = required entry
        va = f.get("visual_assist")
        cgv = (0x2000 if va else 0) | (4 if f.get("required") else 0)
        cg = (f' CGStyle="{cgv}"' if cgv else "") + (f' AssocDescId="{d_oid}"' if d else "")
        ovr = f'<et:DdOverrides nDispDecimals="65535" szSearchForm={qa(va)}/>' if va else ""
        if filt:
            grp = ' DBGroupID="1"'
        else:
            group_id += 1
            grp = f' DBGroupID="{group_id}"'
        cmp = f' CompareStyle={qa(f.get("compare", "EQ"))}' if filt else ""
        ctl.append(f'<FDAEditControl FormName="{form}" TabOrderIndex="{next_tab()}"{grp} LeftCoordinate="{edit_left}" '
                   f'TopCoordinate="{top}" Width="{width}" Height="12" '
                   f'WinStyleFlag="{1082261632 if hidden else 1350762624}" '
                   f'OverrideTextFlag="true" TextId="{tid(name)}" ObjectId="{e_oid}" '
                   f'WindowItemId="{5000 + e_oid}" StandardFlags="{sflags}"{cg}{cmp}'
                   f'>{ref}{ovr}</FDAEditControl>')
        register(obj_name(name), e_oid, typ, where)
        if l_oid:
            statics.append(label_static(f, top, lbl_left, lbl_w, l_oid, "" if filt else grp))
        if d:
            dd_d = a.dd(d["dd"], where)
            statics.append(f'<FDAControl FormName="{form}" TabOrderIndex="{{tab}}"{grp} '
                           f'LeftCoordinate="{edit_left + width + 2}" TopCoordinate="{top}" '
                           f'Width="{d.get("width", 164)}" Height="11" WinStyleFlag="1342177280" OverrideTextFlag="true" '
                           f'TextId="{tid(d["name"])}" ObjectId="{d_oid}" WindowItemId="{5000 + d_oid}" '
                           f'StandardFlags="14336" CGStyle="64" ControlType="STATIC"><et:Dbref szDict="{d["dd"].upper()}"/>'
                           "</FDAControl>")
            register(obj_name(d["name"]), d_oid, dd_d["type"], where)
        return [o for o in (e_oid, l_oid, d_oid) if o]

    def combo_row(f: dict, top: int, filt: bool, lbl_left: int, lbl_w: int, edit_left: int,
                  typ: str, size: int, ref: str, name: str, where: str) -> list[int]:
        """Drop-down combo box: no DBGroupID, StandardFlags 0x3800, WinStyleFlag 0x50030143 (sorted list) or
        0x50030043; "udc" = CGStyle 0x2000 + et:DdOverrides with the UDC edit rule."""
        if filt:
            raise BuildError(f"{where}: a combo box cannot be a filter (use a radio group filter)")
        for k in ("desc", "visual_assist", "required"):
            if f.get(k):
                raise BuildError(f"{where}: {k} is not supported on a combo box")
        hidden = bool(f.get("hidden"))
        sflags = (0x23000 if hidden else 0x3800) | flags(f.get("dd_options", []), DD_OPTIONS, "dd_options")
        ws = (0x50030143 if f.get("sorted", True) else 0x50030043) & ~(0x10000000 if hidden else 0)
        udc = f.get("udc")
        ovr = cg = ""
        if udc:
            sy, _, rt = str(udc).partition("/")
            if not sy or not rt:
                raise BuildError(f'{where}: udc must be "<product code>/<record type>", e.g. "00/DT"')
            cg = ' CGStyle="8192"'
            ovr = (f'<et:DdOverrides szAS400EditRule="UDC" szAS400EditParm1={qa(sy)} szAS400EditParm2={qa(rt)} '
                   'szSearchForm="W0005SB"/>')
        o = new_oid()
        l_oid = None if hidden else new_oid()
        width = f.get("width") or min(200, max(60, 8 * size + 30))
        ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="{edit_left}" '
                   f'TopCoordinate="{top}" Width="{width}" Height="13" WinStyleFlag="{ws}" OverrideTextFlag="true" '
                   f'TextId="{tid(name)}" ObjectId="{o}" WindowItemId="{5000 + o}" StandardFlags="{sflags}"{cg} '
                   f'ControlType="COMBOBOX">{ref}{ovr}</FDAControl>')
        key = obj_name(name)
        register(key, o, typ, where)
        combos.add(key)
        if l_oid:
            statics.append(label_static(f, top, lbl_left, lbl_w, l_oid))
        return [x for x in (o, l_oid) if x]

    def toggle_row(f: dict, ctype: str, top: int, filt: bool, lbl_left: int, lbl_w: int, edit_left: int,
                   typ: str, ref: str, name: str, where: str) -> list[int]:
        """Check box or radio button group: caption = the control's own TextId, StandardFlags 0x3800, no
        DBGroupID; ControlValue = TextId of "checked<TAB>unchecked" (check box) or of the button's value; filter
        radio buttons with a value carry CompareStyle, the one without a value is "All"."""
        for k in ("desc", "visual_assist", "required"):
            if f.get(k):
                raise BuildError(f"{where}: {k} is not supported on a {ctype}")
        hidden = bool(f.get("hidden"))
        sflags = 0x3800 | (0x20000 if hidden else 0) | flags(f.get("dd_options", []), DD_OPTIONS, "dd_options")
        out = []
        if ctype == "checkbox":
            if filt:
                raise BuildError(f"{where}: a check box cannot be a filter (use a radio group)")
            vals = f.get("values")
            if vals is not None and (not isinstance(vals, list) or len(vals) != 2
                                     or not all(isinstance(v, str) and v for v in vals)):
                raise BuildError(f'{where}: values must be ["<checked>", "<unchecked>"]')
            o = new_oid()
            label = f.get("label") or name
            ws = 0x50030003 if not hidden else 0x40030003
            cv = f' ControlValue="{tid(vals[0] + chr(9) + vals[1])}"' if vals else ""
            ctl.append(f'<FDACheckBoxControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="{lbl_left}" '
                       f'TopCoordinate="{top}" Width="{f.get("width") or max(60, 6 * len(label) + 24)}" Height="12" '
                       f'WinStyleFlag="{ws}" OverrideTextFlag="true" TextId="{tid(label)}" ObjectId="{o}" '
                       f'WindowItemId="{5000 + o}" StandardFlags="{sflags}"{cv}>{ref}</FDACheckBoxControl>')
            register(obj_name(name), o, typ, where)
            toggles.add(obj_name(name))
            return [o]
        opts = f.get("options") or []
        if not isinstance(opts, list) or len(opts) < 2 or not all(isinstance(x, dict) and x.get("label") for x in opts):
            raise BuildError(f"{where}: a radio group needs at least 2 options with a label")
        l_oid = None if hidden else new_oid()
        left = edit_left
        for opt in opts:
            o = new_oid()
            label = str(opt["label"])
            val = opt.get("value")
            if val is None and not filt:
                raise BuildError(f"{where}: radio option {label} needs a value")
            w = opt.get("width") or max(40, 6 * len(label) + 24)
            ws = 0x50030009 if not hidden else 0x40030009
            cmp = f' CompareStyle={qa(f.get("compare", "EQ"))}' if filt and val is not None else ""
            cv = f' ControlValue="{tid(str(val))}"' if val is not None else ""
            ctl.append(f'<FDARadioButtonControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="{left}" '
                       f'TopCoordinate="{top}" Width="{w}" Height="12" WinStyleFlag="{ws}" OverrideTextFlag="true" '
                       f'TextId="{tid(label)}" ObjectId="{o}" WindowItemId="{5000 + o}" '
                       f'StandardFlags="{sflags}"{cmp}{cv}>{ref}</FDARadioButtonControl>')
            key = obj_name(opt.get("name") or label)
            register(key, o, typ, where)
            toggles.add(key)
            out.append(o)
            left += w + 6
        if l_oid:
            statics.append(label_static(f, top, lbl_left, lbl_w, l_oid))
            out.append(l_oid)
        return out

    form_w = {"fix_inspect": 500, "message": 378}.get(kind, 750 if sub else 766)
    box: tuple[int, int] | None = None      # (top, height) of the group box around filters / header fields
    y = 6
    if filters:     # label Left 13 (68 wide), edit Left 83, rows from 9
        for row, f in enumerate(filters):
            control_row(f, 9 + ROW_H * row, True, 13, 68, 83, gv, gview)
        box = (0, 16 + ROW_H * len(filters))
        y = box[1] + 2
    vis = [f for f in fields if not (isinstance(f, dict) and f.get("hidden"))]
    if fields:
        row = 0
        for f in fields:
            hidden = isinstance(f, dict) and f.get("hidden")
            control_row(f, 6 if hidden else 9 + ROW_H * row, False, 13, 100, 115, hv, view)
            row += 0 if hidden else 1
        if kind == "header_detail":
            box = (0, 16 + ROW_H * len(vis))
            y = box[1] + 2
        else:
            y = 9 + ROW_H * len(vis) + 4
    tab_ctl: dict[str, int] = {}        # ER: FC Tab = the tab control, TP <page title> = a page
    tp: dict[str, int] = {}
    if tabs:
        tab_oid = new_oid()
        tab_ctl["Tab"] = tab_oid
        rows = max(len(t["fields"]) for t in tabs)
        tab_h = 30 + ROW_H * rows
        ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="6" '
                   f'TopCoordinate="{y}" Width="{form_w - 12}" Height="{tab_h}" WinStyleFlag="1342242816" '
                   f'OverrideTextFlag="true" TextId="{tid("Tab")}" ObjectId="{tab_oid}" '
                   f'WindowItemId="{5000 + tab_oid}" StandardFlags="14336" ControlType="TAB"/>')
        for p, page in enumerate(tabs, start=1):
            p_oid = new_oid()
            if obj_name(page["title"]) in tp:
                raise BuildError(f"{form}: duplicate tab page title {page['title']}")
            tp[obj_name(page["title"])] = p_oid
            a.fda(f"13.{form}.{tab_oid}.{p}.0",
                  f'<FDATabPage FormName="{form}" TabControlObjectId="{tab_oid}" PageNumber="{p}" '
                  f'TabPageTitleId="{tid(page["title"])}" ObjectId="{p_oid}"/>')
            children = []
            for r, f in enumerate(page["fields"]):
                children += control_row(f, y + 22 + ROW_H * r, False, 19, 100, 121, hv, view)
            for s, c in enumerate(children, start=1):
                a.fda(f"14.{form}.{tab_oid}.{p}.{s}",
                      f'<FDATabPageChild FormName="{form}" TabControlObjectId="{tab_oid}" PageNumber="{p}" '
                      f'SequenceNumber="{s}" ChildObjectId="{c}"/>')
        y += tab_h + 4

    pb: dict[str, tuple[int, str]] = {}

    def push_buttons(buttons: list, top: int) -> None:
        for i, b in enumerate(buttons):
            if not isinstance(b, dict) or not re.fullmatch(r"\w+", str(b.get("name") or "")):
                raise BuildError(f"{form}: every push button needs a name (letters, digits, _)")
            beh = str(b.get("behavior", "CUSTOM")).upper()
            if beh not in PUSH_BEHAVIORS:
                raise BuildError(f"{form}: push button behavior {beh} unknown; known: {', '.join(PUSH_BEHAVIORS)}")
            o = new_oid()
            # message forms: the first button is the default, buttons 1 and 2 are IDOK / IDCANCEL; subform
            # buttons use 5000 + id
            ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" PushButtonAutoBehavior="PUSHB_{beh}" '
                       f'LeftCoordinate="{(6 if sub else 20) + 90 * i}" TopCoordinate="{top}" Width="62" Height="12" '
                       f'WinStyleFlag="{1342373889 if i == 0 and not sub else 1342373888}" OverrideTextFlag="true" '
                       f'TextId="{tid(b.get("label", b["name"]))}" ObjectId="{o}" '
                       f'WindowItemId="{i + 1 if i < 2 and not sub else 5000 + o}" StandardFlags="14336" '
                       'ControlType="PUSHBUTTON"/>')
            if b["name"] in pb:
                raise BuildError(f"{form}: duplicate push button {b['name']}")
            pb[b["name"]] = (o, b.get("label", b["name"]))

    if kind == "message":
        lines = fd.get("text", [])
        if isinstance(lines, str):
            lines = [lines]
        for i, text in enumerate(lines):
            o = new_oid()
            ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="10" '
                       f'TopCoordinate="{9 + 12 * i}" Width="357" Height="12" WinStyleFlag="1342177281" '
                       f'OverrideTextFlag="true" TextId="{tid(text)}" ObjectId="{o}" WindowItemId="{5000 + o}" '
                       'StandardFlags="14336" ControlType="STATIC"/>')
        y = 9 + 12 * len(lines) + 10
        push_buttons(fd.get("push_buttons") or [{"name": "OK", "behavior": "OK"}], y)
        y += 12 + 11

    grid_h = fd.get("grid_height", 100 if sub else 180)
    if ft.grid:
        gws = 0x50030000 | flags(fd["grid_style"], GRID_STYLES, "grid_style") if "grid_style" in fd else ft.gws
        gcg = flags(fd["grid_options"], GRID_OPTIONS, "grid_options") if "grid_options" in fd else ft.gcg
        if pc:
            topts = flags(fd.get("tree_options", []), TREE_OPTIONS, "tree_options")
            gcg |= (0x70080 & ~topts) | (topts & 0x80000)
        join = ""
        if kind == "header_detail":
            keys = view_keys(a.specs, view)
            galiases = {al for _, al in gv}
            missing = [k for k in keys if k not in galiases]
            if not keys or missing:
                raise BuildError(f"{form}: the grid view {gview} must contain the header key columns "
                                 f"{', '.join(keys) or '(no primary keys known for ' + view + ')'}")
            join = f' NumberJoinColumns="{len(keys)}"'
        ctl.append(f'<FDAGridControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="6" '
                   f'TopCoordinate="{y}" Width="{form_w - 16}" Height="{grid_h}" WinStyleFlag="{gws}" '
                   f'OverrideTextFlag="true" TextId="{tid("Parent/Child" if pc else "Grid")}" ObjectId="{grid_oid}" '
                   f'WindowItemId="{967 if pc else 5000 + grid_oid}" StandardFlags="14336"'
                   + (f' CGStyle="{gcg}"' if gcg else "") + f' BusinessViewName="{gview}"{join}'
                   + (' ControlType="PC"/>' if pc else ' HTMLGridRowCount="10"/>'))
        y += grid_h + (6 if sub else 23)
    if sub and fd.get("push_buttons"):
        push_buttons(fd["push_buttons"], y)
        y += 12 + 6
    # subform proxies: embedded = no ControlType, StandardFlags 14339; reusable = SUBFORMPROXYALIAS, 14337
    sf: dict[str, tuple[int, str]] = {}
    for s in fd.get("subforms", []):
        if not isinstance(s, dict) or not s.get("name") or not s.get("form"):
            raise BuildError(f"{form}: every subform needs name and form")
        sname = str(s["form"]).upper()
        if sname not in a.subforms:
            raise BuildError(f"{form}: subform {sname} is not a subform form of this application")
        s_h = s.get("height") or a.subforms[sname][0]
        o = new_oid()
        alias = sname in a.reusable
        ctl.append(f'<FDASubFormProxy FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="6" '
                   f'TopCoordinate="{y}" Width="{form_w - 16}" Height="{s_h}" WinStyleFlag="1342242816" '
                   f'ObjectId="{o}" WindowItemId="{5000 + o}" StandardFlags="{14337 if alias else 14339}" '
                   f'SubFormProxyName="{sname}" SubFormProxyApp="{app}"'
                   + (' ControlType="SUBFORMPROXYALIAS"' if alias else "") + "/>")
        if s["name"] in sf:
            raise BuildError(f"{form}: duplicate subform name {s['name']}")
        sf[s["name"]] = (o, sname)
        y += s_h + 6
    if box:
        b_oid = new_oid()
        ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" LeftCoordinate="6" Width="{form_w - 15}" '
                   f'Height="{box[1]}" WinStyleFlag="1342177287" TextId="{tid(None)}" ObjectId="{b_oid}" '
                   f'WindowItemId="{5000 + b_oid}" StandardFlags="14336" ControlType="GROUPBOX"/>')
    # text variables: 1x1 FDAControl TEXTVAR without coordinates (ER: TV <name>)
    tv: dict[str, int] = {}
    for name, text in (fd.get("text_variables") or {}).items():
        if not re.fullmatch(r"\w+", name) or name in tv:
            raise BuildError(f"{form}: text variable name {name} must be a unique word")
        o = new_oid()
        tv[name] = o
        ctl.append(f'<FDAControl FormName="{form}" TabOrderIndex="{next_tab()}" Width="1" Height="1" '
                   f'OverrideTextFlag="true" TextId="{tid(text)}" ObjectId="{o}" ControlType="TEXTVAR"/>')
    ctl += [s.replace("{tab}", str(next_tab())) for s in statics]
    for n, c in enumerate(ctl, start=1):
        a.fda(f"3.{form}.{n}.0.0", c)

    # grid columns
    gc: dict[str, tuple[int, str]] = {}
    bc: dict[tuple[str, str], str] = {}
    bc_view: dict[tuple[str, str], str] = {}
    for seq, c in enumerate(fd.get("columns", []), start=1):
        if not isinstance(c, dict) or not c.get("dd"):
            raise BuildError(f"{form}: every grid column needs dd (data dictionary alias)")
        c = dict(c, dd=str(c["dd"]).upper(), **({"table": str(c["table"]).upper()} if c.get("table") else {}))
        o = new_oid()
        ctitle = c.get("title")
        where = f"{form} column {c['dd']}"
        if c.get("table"):
            if (c["table"], c["dd"]) not in gv:
                raise BuildError(f"{where}: {c['table']}.{c['dd']} is not a column of {gview}")
            typ, size = a.col_type(gv, (c["table"], c["dd"]), where)
            bc[(c["table"], c["dd"])] = typ
            ref, cflags = dbref(c["table"], c["dd"]), 14336
        else:
            d = a.dd(c["dd"], where)
            typ, size = d["type"], d["length"] or default_size(d["type"])
            ref, cflags = dbref(None, c["dd"]), 2147497984          # non-database column
            if not ctitle and "name" not in c:
                raise BuildError(f"{where}: a non-database column needs a title or name")
        cflags |= flags(c.get("dd_options", []), DD_OPTIONS, "dd_options")
        # hidden column: 0x800 off, 0x20000 on, no Visible attribute; ER still reads and writes GC <name>
        hidden = bool(c.get("hidden"))
        if hidden:
            cflags = (cflags & ~0x800) | 0x20000
        if c.get("tree"):                   # belongs to the tree | hidden in the grid
            cflags |= 0xC0
        name = c.get("name") or obj_name(ctitle or c["dd"])
        if name in gc:
            raise BuildError(f"{form}: duplicate grid column name {name}")
        gc[name] = (o, typ)
        # cell control: check box CgStyle 0x10000 + ValueText; combo 0x1000; hyperlink Flags 0x4800000; icon 0x200000
        ctype, extra = c.get("control", "edit"), ""
        if ctype == "checkbox":
            vals = c.get("values")
            if vals is not None and (not isinstance(vals, list) or len(vals) != 2
                                     or not all(isinstance(v, str) and v for v in vals) or vals[0] == vals[1]):
                raise BuildError(f'{form} column {name}: values must be ["<checked>", "<unchecked>"]')
            extra = ' CgStyle="65536"' + (f' ValueText="{tid(chr(9).join(vals))}"' if vals else "")
        elif ctype == "combo":
            extra = ' CgStyle="4096"'
        elif ctype == "hyperlink":
            cflags |= 0x04800000
        elif ctype == "icon":
            extra = ' CgStyle="2097152"'
        elif ctype != "edit":
            raise BuildError(f'{form} column {name}: control must be "edit", "checkbox", "combo", "hyperlink" or "icon"')
        if ctype != "checkbox" and "values" in c:
            raise BuildError(f"{form} column {name}: values is only valid on a check box column")
        if ctype == "hyperlink" and c.get("input"):
            raise BuildError(f"{form} column {name}: a hyperlink column cannot be input capable")
        if ctype in ("checkbox", "combo") and not c.get("input", True):
            raise BuildError(f"{form} column {name}: a {ctype} column must be input capable")
        chars = c.get("width") or max(size, *(len(t) for t in str(ctitle or "").split("\n")), 6)
        t_attr = (f'OverrideText="true" ColumnTitleId="{tid(str(ctitle).replace(chr(10), chr(13) + chr(10)))}" '
                  if ctitle else f'ColumnTitleId="{tid(None)}" ')
        vis = "" if hidden else 'Visible="true" '
        a.fda(f"5.{form}.{grid_oid}.0.{seq}",
              f'<FDAColumn FormName="{form}" GridID="{grid_oid}" SequenceNumber="{seq}" ObjectID="{o}" {t_attr}'
              f'NumberOfTextChar="{chars}" {vis}'
              f'InputCapable="{"true" if c.get("input", ctype != "hyperlink") else "false"}" '
              f'SortOrder="A"{extra} Flags="{cflags}">{ref}<et:DdOverrides/></FDAColumn>')
    for k, (typ, _) in gv.items():
        bc.setdefault(k, typ)
        bc_view[k] = gview
    for k, (typ, _) in hv.items():     # header columns win where the header and grid views share a table
        bc.setdefault(k, typ)
        bc_view[k] = view
    bc = {k: v for k, v in bc.items() if v}

    # form interconnect data structure (DSTMPL) and its mapping to view columns (FDADSTemplateExtension)
    fi_members = er.interconnect_items(fd.get("interconnect") or [], form)
    fi = {f: (i, t) for f, (i, t, _) in fi_members.items()}
    det, ext, total = [], [], 0
    for f, (i, typ, it) in fi_members.items():
        ln = fi_length(typ, it.get("size"))
        total += ln
        det.append(f'<DSTemplateDetail ItemID="{i}" DisplaySequence="{i - 1}" '
                   f'CopyWord="{"EMPTY" if sub else "INANDOUT"}" DDAlias="{str(it["dd"]).upper()}" '
                   f'FieldName="{f}" LengthInVersData="{ln}"/>')
        if sub:     # subform data structure: TemplateType SUBFORM, CopyWord EMPTY, no view mapping
            if it.get("bc"):
                raise BuildError(f"{form} interconnect {f}: bc is not supported on a subform")
            continue
        if it.get("bc"):
            t, _, al = str(it["bc"]).upper().partition(".")
            if (t, al) not in hv:
                raise BuildError(f"{form} interconnect {f}: {it['bc']} is not a column of {view}")
            to = f'<DSOBJBSTableColumn szView="{view}">{dbref(t, al)}</DSOBJBSTableColumn>'
        else:
            to = "<DSOBJUndefined/>"
        head = attrs([("itemId", i), ("displaySeq", i - 1 or None), ("copyWord", "INANDOUT"),
                      ("dictionaryId", str(it["dd"]).upper()), ("dataItem", f)])
        ext.append(f'<DSItem {head}>'
                   f'<DsObjFrom><DSOBJMember szTmplName="{form}" idItem="{i}"/></DsObjFrom><DsObjTo>{to}</DsObjTo>'
                   "</DSItem>")
    if fi_members and sub:
        a.files[f"DSTMPL/{form}.xml"] = (
            f'{XML_DECL}<DSTemplate {NS_ATTRS} DsTemplateName="{form}" TemplateType="SUBFORM" '
            f'ShortTemplateName="SI {form}" Owner="*EVEREST" NextItemID="{len(det) + 1}"><DSTemplateDetails>'
            + "".join(det) + "</DSTemplateDetails></DSTemplate>")
    elif fi_members:
        a.files[f"DSTMPL/{form}.xml"] = (
            f'{XML_DECL}<DSTemplate {NS_ATTRS} DsTemplateName="{form}" TemplateType="FORM" ShortTemplateName="FI {form}" '
            f'Owner="*EVEREST" NextItemID="{len(det) + 1}" LengthInVersData="{total}"><DSTemplateDetails>'
            + "".join(det) + "</DSTemplateDetails></DSTemplate>")
        a.fda(f"8.{form}.0.272.0", f'<FDADSTemplateExtension FormName="{form}">{"".join(ext)}</FDADSTemplateExtension>')

    # event rules
    def event_spec(link_obj: int | None, event: int, body: str) -> None:
        for n, x in gbr_files(app, form, link_obj, event, body).items():
            a.files[n] = x

    va: dict[str, tuple[str, str]] = {}
    gbrvar = []
    for n, v in enumerate(fd.get("variables", []), start=100):
        if not isinstance(v, dict):
            raise BuildError(f"{form}: every variable must be an object")
        vname, x, typ = er.variable_xml(n, dict(v, dd=str(v.get("dd") or "").upper()), 8, "frm_", form, a.specs)
        if vname in va:
            raise BuildError(f"{form}: duplicate form variable {vname}")
        va[vname] = (x, typ)
        gbrvar.append(f'<GBRVAR szVariableName="{vname}">{x}</GBRVAR>')
    if gbrvar:      # event 65535 = the form variable declarations
        event_spec(None, 65535, "".join(gbrvar))

    def call_form(t_app: str, t_form: str, version: str | None, maps: list, ctx: dict, line: str) -> str:
        return call_form_xml(t_app, t_form, version, a.call_target(t_app.upper(), t_form.upper()), maps, ctx, line)

    ctx = er.new_context(a.specs, view=view or "", gview=gview, form=form, va=va, bc=bc, bc_view=bc_view, fc=fc,
                         gc=gc, fi=fi, hc=hc, pb=pb, sf=sf, grid_oid=grid_oid, subform=sub, sid=form,
                         call_form=call_form, po=a.po, tabs=tab_ctl, tp=tp, tv=tv, pc=pc, warnings=a.warnings,
                         now=a.now)
    # parent -> subform data structure mapping, copied by Notify Child / Trigger Default Child Action
    for s in fd.get("subforms", []):
        p_oid, sname = sf[s["name"]]
        members = a.subforms[sname][1]
        items = []
        maps = s.get("map", [])
        if isinstance(maps, str):
            maps = [maps]
        for opnd, op, alias in er._maps(", ".join(maps), "->|<-|<>", f"{form} subform {s['name']}"):
            if alias not in members:
                raise BuildError(f"{form} subform {s['name']}: {sname} has no member {alias} "
                                 f"(members: {', '.join(members) or 'none'})")
            item, mtype, _ = members[alias]
            x, otyp = er.operand(opnd, ctx)
            if otyp and otyp != mtype:
                a.warnings.append(f"{form} maps {otyp} {opnd} to {mtype} {sname}.{alias}")
            cw = {"->": "IN", "<-": "OUT", "<>": "INANDOUT"}[op]
            items.append((item, f'<DSItem itemId="{item}" copyWord="{cw}"><DsObjFrom>{x}</DsObjFrom><DsObjTo>'
                                f'<DSOBJMember szTmplName="{sname}" idItem="{item}"/></DsObjTo></DSItem>'))
        a.fda(f"8.{form}.0.32771.{p_oid}",
              f'<FDADSTemplateExtension FormName="{form}" EventId="32771" ChildSubformProxyId="{p_oid}">'
              + "".join(x for _, x in sorted(items)) + "</FDADSTemplateExtension>")
    for ev, lines in (fd.get("events") or {}).items():
        if ev not in FORM_EVENTS:
            raise BuildError(f"{form}: unsupported form event {ev}; supported: {', '.join(FORM_EVENTS)}")
        lines = common.lines(lines, f"{form} {ev}")
        event_spec(None, FORM_EVENTS[ev], GBR_HEAD + "".join(er.compile_lines(lines, ctx)))
        a.warnings += [f"{form} {ev}: {w}" for w in er.grid_lint(lines)]
    for obj, evs in (fd.get("object_events") or {}).items():
        okind, _, ref = obj.partition(" ")
        if obj == "Grid" and ft.grid:
            okind, o = "Grid", grid_oid
        elif okind in ("FC", "GC", "HC", "PB") and ref in ctx[okind.lower()]:
            o = ctx[okind.lower()][ref][0]
        elif okind == "TP" and ref in tp:
            o = tp[ref]
        else:
            raise BuildError(f"{form} object_events: unknown object {obj} (FC/GC/HC/PB/TP <name> or Grid; "
                             f"FC: {', '.join(fc) or 'none'}; GC: {', '.join(gc) or 'none'}; "
                             f"HC: {', '.join(hc) or 'none'}; PB: {', '.join(pb) or 'none'}; "
                             f"TP: {', '.join(tp) or 'none'})")
        events = (TOGGLE_EVENTS if okind == "FC" and ref in toggles else
                  COMBO_EVENTS if okind == "FC" and ref in combos else
                  {**CONTROL_EVENTS["Grid"], **TREE_EVENTS} if okind == "Grid" and pc else CONTROL_EVENTS[okind])
        if not isinstance(evs, dict):
            raise BuildError(f"{form} {obj}: expected {{event: [lines]}}")
        for ev, lines in evs.items():
            if ev not in events:
                raise BuildError(f"{form} {obj}: unsupported event {ev}; supported: {', '.join(events)}")
            lines = common.lines(lines, f"{form} {obj} {ev}")
            event_spec(o, events[ev], GBR_HEAD + "".join(er.compile_lines(lines, ctx)))
            a.warnings += [f"{form} {obj} {ev}: {w}" for w in er.grid_lint(lines)]

    cgs = ft.cg | flags(fd.get("options", []), FORM_OPTIONS, "form option")
    # media object (attachment) structures: standard processing bits 0x1F0000 plus 0x200000 header / 0x400000
    # detail structure; the runtime ignores the structure without them
    for ev, bit in (("media_object_header", 0x200000), ("media_object_detail", 0x400000)):
        if ev in (fd.get("events") or {}):
            cgs |= 0x1F0000 | bit
    if sub:
        state = ' StateFlags="96"' if kind == "edit_subform" else ""
        a.fda(f"17.{form}.0.0.0", f'<FDASubForm FormName="{form}" BusinessViewName="{view}" TextId="{form_tid}" '
              f'Width="{form_w}" Height="{y}" NextPersistentObjectID="{oid + 1}"{state} DSTemplateName="{form}"/>')
        a.subforms[form] = (y, fi_members)
        if kind == "edit_subform":
            a.reusable.add(form)
    else:
        if kind == "power_edit" and not view:
            cgs = (cgs & ~5) | 15
        a.fda(f"2.{form}.0.0.0", f'<FDAForm FormName="{form}"' + (f' BusinessViewName="{view}"' if view else "")
              + f' FormType="{ft.ftype}" Width="{form_w}" Height="{y}" GUIStyleFlag="3503226880" '
              f'FormTitleId="{form_tid}" NextObjectId="{oid + 1}" CGStyle="{cgs}"/>')
    a.files[f"SVRDTL/{app}.{form}.xml"] = (
        f'{XML_DECL}<ASVRDetail {NS_ATTRS} ApplicationName="{app}" FormName="{form}"'
        + (' IsEntryPoint="true"' if entry else "")
        + (f' FormInterconnectTemplateName="{form}"' if fi_members and not sub else "") + "/>")
    return form, title, ft.fmpt


def view_keys(specs, view: str) -> list[str]:
    """Primary key aliases of a view's primary table: the layout's primary_keys, else the table's primary index."""
    raw = lookup.view_raw(specs, view)
    keys = [str(k).upper() for k in raw.get("primary_keys") or []]
    if keys:
        return keys
    table = raw.get("primary_table") or (raw.get("tables") or [{}])[0].get("table")
    if not table:
        return []
    lay = lookup.table_layout(specs, table, need_types=False)
    return list(lay.indexes.get(lay.primary, []))


def build_specs(defn: dict, specs) -> tuple[App, str, list[tuple[str, str, str]]]:
    """(App with its spec files, description, [(form, title, F9865 form type)])."""
    a = App(defn, specs, clock())
    desc = common.text(defn, "description", a.name, 60)
    forms = defn.get("forms")
    if forms is None and isinstance(defn.get("form"), dict):
        forms = [dict(defn["form"], type=defn["form"].get("type", "find_browse"))]
    if not isinstance(forms, list) or not forms:
        raise BuildError(f"{a.name}: forms are required (a list of form definitions)")
    names = [str(f.get("name") or "").upper() if isinstance(f, dict) else "" for f in forms]
    if len(set(names)) != len(names):
        raise BuildError(f"{a.name}: duplicate form names")
    a.form_defs = {n: f for n, f in zip(names, forms)}
    a.tid(desc)     # 2000 = FDAApplication TextId (application title)
    # subforms first: the proxies and parent mappings need the subform height and members
    built = {i: build_form(a, fd, i == 0) for i, fd in enumerate(forms)
             if isinstance(fd, dict) and fd.get("type") in SUBFORM_TYPES}
    built |= {i: build_form(a, fd, i == 0) for i, fd in enumerate(forms) if i not in built}
    out = [built[i] for i in range(len(forms))]
    po = f' ProcessingOptionTemplate="{a.po["name"]}"' if a.po else ""
    a.fda("1..0.0.0", f'<FDAApplication TextId="2000" NextTextId="{a.next_tid}"{po}/>')
    for t, text in a.texts.items():
        a.files[f"FDATEXT/{a.name}.{t}.  .xml"] = fdatext_xml(a.name, t, text)
    # the PO template is named here too: without it every PO operand fails event rule validation
    a.files[f"SVRHDR/{a.name}.xml"] = (f'{XML_DECL}<ASVRHeader {NS_ATTRS} ApplicationName="{a.name}"'
                                       + (f' ProcessingOptionTemplateName="{a.po["name"]}"' if a.po else "") + "/>")
    for n, x in a.files.items():
        try:
            ET.fromstring(x.encode("utf-8"))
        except ET.ParseError as e:
            raise BuildError(f"internal error: {n} is not well-formed: {e}") from None
    return a, desc, out


@api.register("appl", "new interactive application: name P55..., description, po_template, forms [{type, name, "
                      "title, view, filters, fields, tabs, columns, buttons, exits, interconnect, events, "
                      "object_events, subforms}]", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    a, desc, forms = build_specs(defn, specs)
    sy = common.system_code(defn)
    st = stamp_from(defn)
    inner = specs_zip([(n, a.files[n]) for n in sorted(a.files)], st.zip_time)
    f9860 = f9860_appl(a.name, desc, sy, st, a.po["name"] if a.po else "")
    manifest = manifest_xml("APPL", a.name, desc, ["specs.zip", "F9860.xml", "F9861.xml", "F9865.xml"],
                            newline=False)
    par = zip_bytes([Entry(n, b, st.zip_time) for n, b in (
        ("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")),
        ("F9861.xml", f9861_appl(a.name, st).encode("utf-8")),
        ("F9865.xml", f9865_xml(a.name, forms, sy, st).encode("utf-8")), ("manifest.xml", manifest))])
    nev = sum(n.startswith("GBRSPEC/") for n in a.files)
    return api.BuildResult("appl", a.name, "APPL", par, warnings=a.warnings, summary=[
        f"{a.name}: {len(forms)} form(s) ({', '.join(f'{f} {t}' for f, _, t in forms)}), {len(a.files)} spec files, "
        f"{nev} event rule specs",
        "after the restore: open the entry form in the web client; an interactive version (appl_version) is only "
        "needed for processing option values"])
