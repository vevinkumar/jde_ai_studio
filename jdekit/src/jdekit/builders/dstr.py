"""Data structure generators: processing option templates (DSTR, TemplateType PO, T...), business function data
structures (DSTR, TemplateType BSFN, D...) and media object data structures (OMW type GT, TemplateType MEDIA_OBJECT).

specs.zip: POTEXT/<T>.<type>.<page>.<seq>..xml (F98306 rows: item texts type 1, tab title type 3; PO templates
only), then DSTMPL/<name>.xml (<DSTemplate> with one <DSTemplateDetail> per member in ItemID order).
LengthInVersData = bytes of a member in the version blob: String 2 * (length + 1), Char 2, Date 6, MathNumeric
50, Integer / ID 4, UTime 16.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from .. import lookup
from ..errors import BuildError
from ..par import NS_ATTRS, ROW_DECL, XML_DECL, Entry, attrs, f9860_row, f9861_row, manifest_xml, set_col, \
    stamp_from, zip_bytes
from . import common

PO_TYPES = (T.STRING, T.CHAR, T.MATH, T.DATE)

HELP = """Kind "dstr": a data structure (OMW type DSTR): a processing option template ("type": "PO", name T...)
or a business function data structure ("type": "BSFN", name D...). Kind "gt": a media object data structure
(OMW type GT, name GT...).

Business function data structure ("type": "BSFN"):
  {"name": "D55DEMO1", "type": "BSFN", "description": "Get Demo Status",
   "items": [{"dd": "MCU", "io": "IN", "required": true}, {"dd": "DL01", "io": "OUT"},
             {"dd": "EV01", "field": "cErrorFlag", "io": "OUT"}]}
  * io IN / OUT / BOTH (default BOTH); required -> the member is required
  * type and string length come from the data dictionary; the default member name is the type prefix
    (sz, c, mn, jd, n, id, ut) + the DD item's C name (szDescription001 for DL01); give "field" to choose one
  * the result's files hold <name>.h: the typedef block for a C business function header

Processing option template ("type": "PO", the default):
  {"name": "T55DEMO1", "description": "Demo Report Options", "tab": "Limits",
   "items": [{"field": "mnPrintLimit_MATH01", "dd": "MATH01", "text": ["1. Rows to print", "   Blank = 50"]},
             {"field": "cDeleteOldRows_EV01", "dd": "EV01", "text": ["2. Delete earlier rows (1 = yes)"]}]}
  * items in display order; ItemID = position unless "item_id" is given
  * the member type comes from the field name prefix: sz String (size = DD length, from the data dictionary
    unless given), c Char, mn MathNumeric, jd Date; without "field" the name is made from the DD item
  * "text": the lines shown next to the item on the processing option tab; one tab ("tab" = its title)
  * optional "base" (template it was copied from), "short_name" (default "PO 0")
  A report uses the template through "po_template" (kinds ube / ube_patch); its event rules read the members
  as PO <field>.

Media object data structure (kind "gt", or "type": "GT"):
  {"name": "GT55DEMO1", "description": "Demo Attachments", "items": [{"dd": "MCU"}, {"dd": "DOCO"}]}
  * the key of the media object; members as for BSFN data structures without io / required
""" + common.COMMON_KEYS


def _kind(defn: dict, default: str) -> str:
    k = str(defn.get("type", default)).upper()
    if k not in ("PO", "BSFN", "GT"):
        raise BuildError("type must be PO, BSFN or GT")
    return k


def _c_member(dd: dict) -> str:
    name = re.sub(r"\W", "", dd.get("c_name") or "")
    if not name:
        name = "".join(w[:1].upper() + w[1:].lower() for w in re.findall(r"[A-Za-z0-9]+", dd.get("description") or ""))
    return name or dd["alias"].title()


def resolve(defn: dict, specs, default_kind: str = "PO") -> dict:
    """Checked copy of the definition: every item has field, type, size (String) and item id."""
    d = dict(defn)
    kind = d["type"] = _kind(defn, default_kind)
    name = d["name"] = lookup.check_name({"PO": "po", "BSFN": "ds", "GT": "gt"}[kind], defn.get("name"),
                                          {"PO": "T55DEMO1", "BSFN": "D55DEMO1", "GT": "GT55DEMO1"}[kind])
    common.text(defn, "description", name, 60)
    raw = defn.get("items") or []
    if not raw:
        raise BuildError(f"{name}: items are required")
    items, used = [], {str(it["field"]) for it in raw if isinstance(it, dict) and it.get("field")}
    for n, it in enumerate(raw):
        if not isinstance(it, dict) or not re.fullmatch(r"[0-9A-Z#$@]{1,10}", str(it.get("dd", "")).upper()):
            raise BuildError(f"{name}: item {n + 1} needs dd (a data dictionary alias)")
        it = dict(it, dd=str(it["dd"]).upper())
        if str(it.get("io", "BOTH")).upper() not in ("IN", "OUT", "BOTH"):
            raise BuildError(f"{name}.{it['dd']}: io must be IN, OUT or BOTH")
        it["io"] = str(it.get("io", "BOTH")).upper()
        if kind == "PO" and it.get("field"):
            typ = T.type_from_field(str(it["field"]))
            if typ not in PO_TYPES:
                raise BuildError(f"{name}: {it['field']}: field name must start with sz, c, mn or jd + capital letter")
            it["type"] = typ
            if typ == T.STRING and not isinstance(it.get("size"), int):
                it["size"] = common.dd_item(specs, it["dd"], f"{name}.{it['field']}")["length"]
        else:
            dd = common.dd_item(specs, it["dd"], f"{name} item {it['dd']}")
            it["type"] = dd["type"]
            if kind == "PO" and it["type"] not in PO_TYPES:
                raise BuildError(f"{name}.{it['dd']}: type {it['type']} is not supported in processing options")
            if it["type"] == T.STRING:
                it.setdefault("size", dd["length"])
            if not it.get("field"):
                f = T.PREFIX[it["type"]] + _c_member(dd)
                if f in used:
                    f = f"{f}_{T.c_name(it['dd'])}"
                it["field"] = f
                used.add(f)
        if it["type"] == T.STRING and not isinstance(it.get("size"), int):
            raise BuildError(f"{name}.{it['field']}: String item needs size (DD length)")
        if not re.fullmatch(r"[A-Za-z_]\w{0,31}", str(it["field"])):
            raise BuildError(f"{name}: {it['field']}: letters, digits, _ only (it becomes a C member name)")
        it["item_id"] = int(it.get("item_id", n + 1))
        it["seq"] = n
        items.append(it)
    fields = [it["field"] for it in items]
    if len(set(fields)) != len(fields):
        raise BuildError(f"{name}: duplicate field name")
    ids = [it["item_id"] for it in items]
    if len(set(ids)) != len(ids):
        raise BuildError(f"{name}: duplicate item_id")
    d["items"] = items
    return d


def vers_len(it: dict) -> int:
    return T.value_size(it["type"], it.get("size"))


def _potext(t: str, potp: int, page: int, seq: int, text: str, user: str, jd: str, tm: str) -> str:
    body = escape(text).replace("\r", "&#13;")
    cols = [("OBNM", t), ("POTP", potp), ("ITNUM", page), ("SQNUM", seq), ("LNGP", ""), ("CRTU", user),
            ("UPMJ", jd), ("TDAY", tm), ("PGTX", ""), ("GKEY", ""), ("HELPID1", 0), ("HFNAME", "")]
    return (f"{ROW_DECL}<table name=\"F98306\"><row>"
            + "".join(f'<col name="PT{k}">{escape(str(v))}</col>' for k, v in cols)
            + f'<col name="PTPOTX">{body}</col></row></table>')


def spec_files(d: dict, st) -> list[tuple[str, str]]:
    """[(specs.zip member, xml)] in OMW export order."""
    t, kind = d["name"], d["type"]
    by_id = sorted(d["items"], key=lambda it: it["item_id"])
    total = sum(vers_len(it) for it in d["items"])
    nxt = max(it["item_id"] for it in d["items"]) + 1
    if kind == "GT":
        details = "".join(
            f"<DSTemplateDetail {attrs([('ItemID', it['item_id']), ('DisplaySequence', it['seq']), ('CopyWord', 'EMPTY'), ('DDAlias', it['dd']), ('FieldName', it['field']), ('LengthInVersData', vers_len(it))])}/>"
            for it in by_id)
        head = attrs([("DsTemplateName", t), ("TemplateType", "MEDIA_OBJECT"),
                      ("ShortTemplateName", d.get("short_name", t)), ("Owner", d.get("owner", st.user)),
                      ("NextItemID", nxt), ("LengthInVersData", total)])
        return [(f"DSTMPL/{t}.xml", f"{XML_DECL}<DSTemplate {head} {NS_ATTRS}><DSTemplateDetails>{details}"
                 "</DSTemplateDetails></DSTemplate>")]
    if kind == "BSFN":
        details = "".join(
            f"<DSTemplateDetail {attrs([('ItemID', it['item_id']), ('DisplaySequence', it['seq']), ('CopyWord', 'EMPTY'), ('DDAlias', it['dd']), ('Required', 'true' if it.get('required') else None), ('IOType', it['io']), ('FieldName', it['field']), ('LengthInVersData', vers_len(it))])}/>"
            for it in by_id)
        head = attrs([("DsTemplateName", t), ("TemplateType", "BSFN"), ("ShortTemplateName", f"f() {t}"),
                      ("FullTemplateName", d["description"]), ("Owner", d.get("owner", st.user)),
                      ("SystemCode", common.system_code(d)), ("NextItemID", nxt), ("LengthInVersData", total)])
        return [(f"DSTMPL/{t}.xml", f"{XML_DECL}<DSTemplate {head} {NS_ATTRS}><DSTemplateDetails>{details}"
                 "</DSTemplateDetails></DSTemplate>")]
    files = []
    for it in d["items"]:
        if it.get("text"):
            txt = "\r\n".join(common.lines(it["text"], f"{t}.{it['field']} text"))
            files.append((f"POTEXT/{t}.1.0.{it['seq']}..xml", _potext(t, 1, 0, it["seq"], txt, st.user, st.jd, st.tm)))
    files.append((f"POTEXT/{t}.3.0.0..xml", _potext(t, 3, 0, 0, d.get("tab", "Default"), st.user, st.jd, st.tm)))
    details = "".join(
        f"<DSTemplateDetail {attrs([('ItemID', it['item_id']), ('PageNumber', 0), ('DisplaySequence', it['seq']), ('CopyWord', 'EMPTY'), ('DDAlias', it['dd']), ('FieldName', it['field']), ('LengthInVersData', vers_len(it))])}/>"
        for it in by_id)
    head = attrs([("DsTemplateName", t), ("TemplateType", "PO"), ("ShortTemplateName", d.get("short_name", "PO 0")),
                  ("FullTemplateName", d["description"]), ("SystemCode", common.system_code(d)),
                  ("NextItemID", nxt), ("LengthInVersData", total)])
    files.append((f"DSTMPL/{t}.xml",
                  f"{XML_DECL}<DSTemplate {head} {NS_ATTRS}><DSTemplateDetails>{details}</DSTemplateDetails>"
                  '<DSPageTitles><DSPageTitle PageNumber="0" ShortTitleTextID="0" PageTitleTextID="0"/>'
                  "</DSPageTitles></DSTemplate>"))
    return files


def typedef(name: str, description: str, members: list[tuple[int, str, str, int | None]], when) -> str:
    """The "TYPEDEF for Data Structure" block of a business function header (CRLF); members (item id, field,
    type, string length) are written in item id order, followed by the IDERR macros."""
    lines = ["/*****************************************", " * TYPEDEF for Data Structure",
             f" *    Template Name: {description:<60}", f" *    Template ID:   {name}",
             f" *    Generated:     {when.strftime('%a %b %d %H:%M:%S %Y')}", " *",
             " * DO NOT EDIT THE FOLLOWING TYPEDEF", " *    To make modifications, use the OneWorld Data Structure",
             " *    Tool to Generate a revised version, and paste from", " *    the clipboard.", " *",
             " **************************************/", "", f"#ifndef DATASTRUCTURE_{name}",
             f"#define DATASTRUCTURE_{name}", "", f"typedef struct tagDS{name}", "{"]
    ordered = sorted(members, key=lambda m: m[0])
    for _, field, typ, size in ordered:
        arr = f"[{size + 1}]" if typ == T.STRING else ""
        lines.append(f"  {T.C_TYPES[typ]:<18}{field + arr + ';':<37}")
    lines += [f"}} DS{name}, *LPDS{name};", " "]
    lines += [f"#define {'IDERR' + field + '_' + str(iid):<42}{iid}L" for iid, field, _, _ in ordered]
    lines += ["", "#endif", ""]
    return "\r\n".join(lines)


def typedef_of(d: dict, when) -> str:
    return typedef(d["name"], d["description"],
                   [(it["item_id"], it["field"], it["type"], it.get("size")) for it in d["items"]], when)


def layout_of(defn: dict, specs) -> dict:
    """SpecProvider ds shape of a data structure definition."""
    d = resolve(defn, specs, "BSFN" if str(defn.get("name", "")).upper().startswith("D") else "PO")
    return {"name": d["name"], "type": d["type"],
            "members": [{"name": it["field"], "alias": it["dd"], "item_id": it["item_id"], "type": it["type"],
                         "length": it.get("size"), "decimals": 0, "required": bool(it.get("required")),
                         "io": it["io"]} for it in sorted(d["items"], key=lambda i: i["item_id"])]}


def _build(defn: dict, specs, kind: str) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    d = resolve(defn, specs, kind)
    if kind == "GT" and d["type"] != "GT":
        raise BuildError('kind "gt" builds media object data structures only (type "GT")')
    if kind != "GT" and d["type"] == "GT":
        raise BuildError('build media object data structures with the kind "gt"')
    t, desc, sy, typ = d["name"], d["description"], common.system_code(defn), d["type"]
    otype = "GT" if typ == "GT" else "DSTR"
    st = stamp_from(defn)
    files = spec_files(d, st)
    inner = zip_bytes([Entry(n, x.encode("utf-8"), st.zip_time) for n, x in files])
    f9860 = f9860_row("DSTR", t, desc, sy, st, (("SIBASE", str(defn.get("base", "")).upper()),))
    if typ == "BSFN":
        f9860 = set_col(set_col(f9860, "SIOLCD04", "1"), "SIGTFFU1", "0")
    if typ == "GT":
        for c, v in (("SIFUNO", "GT"), ("SIFUNU", ""), ("SISRCLNG", ""), ("SICLDF", "B"), ("SIOLCD04", "1"),
                     ("SIPID", "P98220W")):
            f9860 = set_col(f9860, c, v)
    manifest = manifest_xml(otype, t, desc, ["specs.zip", "F9860.xml", "F9861.xml"])
    members = [("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")),
               ("F9861.xml", f9861_row(t, st).encode("utf-8")), ("manifest.xml", manifest)]
    par = zip_bytes([Entry(n, b, st.zip_time) for n, b in members])
    extra = {f"{t}.h": typedef_of(d, st.now).encode("utf-8")} if typ == "BSFN" else {}
    total = sum(vers_len(it) for it in d["items"])
    return api.BuildResult("gt" if typ == "GT" else "dstr", t, otype, par, files=extra, summary=[
        f"{t} ({typ}): {len(d['items'])} items, LengthInVersData {total}: "
        + ", ".join(f"{it['item_id']} {it['field']} ({it['dd']}{', ' + it['io'] if typ == 'BSFN' else ''})"
                    for it in d["items"])])


@api.register("dstr", "data structure: processing option template (type PO, T55...) or business function data "
                      "structure (type BSFN, D55...): name, description, items [{dd, field?, io?, text?}]", HELP)
def build_dstr(defn: dict, specs) -> api.BuildResult:
    return _build(defn, specs, "PO")


@api.register("gt", "media object data structure GT55...: name, description, items [{dd}]", HELP)
def build_gt(defn: dict, specs) -> api.BuildResult:
    return _build(dict(defn, type="GT"), specs, "GT")
