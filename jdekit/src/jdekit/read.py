"""Reading PARs: describe(par) and diff(before, after); event rules rendered as readable text.

Each event rule statement renders as one line close to the ER mini-language (render_statement); the same text is
what a report patch's "match" compares against.
"""
from __future__ import annotations

import difflib
import re
import xml.etree.ElementTree as ET
from pathlib import PurePosixPath

from . import events as EV
from .par import ET_NS, NS, Par, get_col, local, read

COPY = {"IN": "->", "OUT": "<-", "INANDOUT": "<>", "EQUAL": "=", "EMPTY": "--"}
FILE_IO_NAMES = {"FETCH_SINGLE": "FetchSingle", "SELECT": "Select", "FETCH_NEXT": "FetchNext", "INSERT": "Insert",
                 "UPDATE": "Update", "DELETE": "Delete", "SELECT_ALL": "SelectAll"}
_SYS: dict | None = None


def _system_names() -> dict:
    """{(tag, attributes without idEVDT): 'SV name' / 'CO name' / 'SL name'} from the ER catalog."""
    global _SYS
    if _SYS is None:
        from .er import catalog
        _SYS = {}
        for kind in ("sv", "co", "sl"):
            for name, v in catalog()[kind].items():
                el = ET.fromstring(v["xml"])
                _SYS.setdefault(_key(el), f"{kind.upper()} {name}")
    return _SYS


def _key(el: ET.Element) -> tuple:
    return local(el.tag), tuple(sorted((k, v) for k, v in el.attrib.items() if k != "idEVDT"))


def _first(e: ET.Element | None) -> ET.Element | None:
    if e is None:
        return None
    for c in e:
        return c
    return None


def _dbref(e: ET.Element) -> str:
    d = e.find(f"{ET_NS}Dbref")
    if d is None:
        d = e
    t, dd = d.get("szTable"), d.get("szDict", "")
    return f"{t}.{dd}" if t else dd


def operand(e: ET.Element | None, names: dict | None = None) -> str:
    """One DSOBJ* operand in mini-language form (VA name, BC T.DD, "literal", SV File_IO_Status ...)."""
    names = names or {}
    if e is None:
        return "?"
    t, a = local(e.tag), e.attrib
    if t == "DSOBJVariable":
        n = names.get("var", {}).get(a.get("idVariable"))
        return f"VA {n}" if n else f"VA #{a.get('idVariable')}({a.get('szDict')})"
    if t == "DSOBJTableColumn":
        return f"TC {_dbref(e)}"
    if t == "DSOBJBSTableColumn":
        return f"BC {_dbref(e)}"
    if t == "DSOBJPrevBSTableColumn":
        return f"PC {_dbref(e)}"
    if t == "DSOBJLiteral":
        vals = []
        for li in e.iter(f"{NS}DSOBJLiteralItem"):
            c = _first(li)
            txt = (c.text or "") if c is not None else ""
            if c is not None and local(c.tag) == "LiteralString":
                vals.append("<Blank>" if txt == "! !" else f'"{txt}"')
            else:
                vals.append(txt)
        return "|".join(vals) if vals else '""'
    if t in ("DSOBJSystemValue", "DSOBJSystemVariable", "DSOBJConstant"):
        n = _system_names().get(_key(e))
        if n:
            return n
        return {"DSOBJSystemValue": "SL", "DSOBJSystemVariable": "SV", "DSOBJConstant": "CO"}[t] + "#" + "/".join(
            v for k, v in sorted(a.items()) if k != "idEVDT")
    if t == "DSOBJReportVariable":
        return f"RV S{a.get('idSection')}#{a.get('idVariable')}" + _label(names, a.get("idSection"), a.get("idVariable"))
    if t == "DSOBJReportConstant":
        return f"RC S{a.get('idSection')}#{a.get('idConstant')}" + _label(names, a.get("idSection"), a.get("idConstant"))
    if t == "DSOBJExpression":
        h = e.find(f"{NS}DSOBJExpressionHeader")
        return h.get("text", "?") if h is not None else "?"
    if t == "DSOBJMember":
        tmpl, item = a.get("szTmplName", ""), a.get("idItem", "")
        kind = names.get("templates", {}).get(tmpl, "MBR")
        field = names.get("members", {}).get((tmpl, item))
        return f"{kind} {field}" if field else f"{kind} {tmpl}#{item}"
    if t == "DSOBJSpecialValue":
        return "<Null Date>" if a.get("nType") == "6" else f"<Special {a.get('nType')}>"
    if t == "DSOBJReportSection":
        return f"RS S{a.get('idSection')}"
    if t == "DSOBJUndefined":
        return ""
    short = {"DSOBJFormControl": "FC", "DSOBJGridColumn": "GC", "DSOBJGridBuffColumn": "GB",
             "DSOBJQBEGridColumn": "QC", "DSOBJHyperItem": "HC", "DSOBJTabPage": "TP", "DSOBJTextVariable": "TV"}
    if t in short:
        oid = a.get("idObject")
        n = names.get("controls", {}).get(oid)
        return f"{short[t]} {n}" if n else f"{short[t]} #{oid}"
    return f"{t}(" + " ".join(f"{k}={v}" for k, v in a.items()) + ")"


def _label(names: dict, sid, oid) -> str:
    n = names.get("objects", {}).get((sid, oid))
    return f"({n})" if n else ""


def render_statement(st: ET.Element, names: dict | None = None) -> str | None:
    """One statement as one line; None for GBREvent / GBROPTIONS."""
    t, a = local(st.tag), st.attrib
    if t == "GBRVAR":
        v = st.find(f"{NS}DSOBJVariable")
        if v is None:
            return f"Variable {a.get('szVariableName')}"
        return f"Variable {a.get('szVariableName')} = {v.get('szDict')} {v.get('dataType')}({v.get('size')})"
    if t == "GBRCOMMENT":
        return st.findtext(f"{NS}text") or "//"
    if t == "GBRASSIGN":
        return f"{operand(_first(st.find(f'{NS}ObjTo')), names)} = {operand(_first(st.find(f'{NS}ObjFrom')), names)}"
    if t == "GBRCRIT":
        return a.get("lpszCritDesc") or ("While" if a.get("type") == "WHILE" else "If") + " <criteria>"
    if t == "GBRElse":
        return "Else"
    if t == "GBREndIf":
        return "End If"
    if t == "GBREndWhile":
        return "End While"
    if t in ("GBREvent",):
        return None
    if t == "GBROPTIONS":
        return "[event disabled]" if a.get("bDisable") == "true" else None
    if t == "GBRBF":
        ps = [f"{operand(_first(p), names)} {COPY.get(p.get('wCopyWord', ''), '?')} #{p.get('idItem')}"
              for p in st.findall(f"{NS}ERPARAM")]
        return f"{a.get('szFuncName')}({a.get('szTmplName')})" + (" " + ", ".join(ps) if ps else "")
    if t == "GBRRI":
        v = operand(_first(st.find(f"{NS}VersionObj")), names)
        ps = [f"{operand(_first(p), names)} {COPY.get(p.get('wCopyWord', ''), '?')} #{p.get('idItem')}"
              for p in st.findall(f"{NS}ERPARAM")]
        asy = ", Async" if a.get("flags") == "1" else ""
        return f"Call Report({a.get('reportName')}, {v}{asy})" + (" " + ", ".join(ps) if ps else "")
    if t == "GBRFI":
        ps = [f"{operand(_first(p), names)} {COPY.get(p.get('wCopyWord', ''), '?')} #{p.get('idItem')}"
              for p in st.iter(f"{NS}ERPARAM")]
        return f"Call Form({a.get('applicationName')}, {a.get('formName')})" + (" " + ", ".join(ps) if ps else "")
    if t == "GBRFileIOOp":
        fio = st.find(f"{NS}DSOBJFileIO")
        name = fio.get("Name") if fio is not None else "?"
        op = a.get("operation", "")
        ps = []
        for p in st.findall(f"{NS}GBRParam"):
            di = p.find(f"{NS}DSItem")
            if di is None or di.get("copyWord") == "EMPTY":
                continue
            to = _first(di.find(f"{NS}DsObjTo"))
            col = _dbref(to).split(".")[-1] if to is not None else "?"
            ps.append(f"{operand(_first(di.find(f'{NS}DsObjFrom')), names)} {COPY.get(di.get('copyWord', ''), '?')} {col}")
        idx = "" if op in ("INSERT", "SELECT_ALL") and a.get("indexId") in (None, "1") else a.get("indexId", "")
        if op == "INSERT" and a.get("indexId") not in (None, "1"):
            idx = a.get("indexId")
        return f"{name}.{FILE_IO_NAMES.get(op, op)}({idx})" + (" " + ", ".join(ps) if ps else "")
    if t == "GBRSLBF":
        return a.get("summary_text") or f"System function {a.get('eFuncType')}"
    return t + " " + " ".join(f"{k}={v}" for k, v in sorted(a.items()) if k != "disabled")


def render_er(root: ET.Element, names: dict | None = None) -> list[str]:
    """A GBRSPEC as indented lines; disabled statements are prefixed with '#'."""
    out, depth = [], 0
    for st in root:
        t = local(st.tag)
        line = render_statement(st, names)
        if line is None:
            continue
        if t in ("GBREndIf", "GBREndWhile"):
            depth = max(depth - 1, 0)
        d = depth - 1 if t == "GBRElse" else depth
        out.append(("# " if st.get("disabled") == "true" else "") + "    " * max(d, 0) + line)
        if t == "GBRCRIT":
            depth += 1
    return out


# --- names of a PAR ---------------------------------------------------------------------------------------------
def _texts(p: Par) -> dict[str, str]:
    out = {}
    for n, r in p.roots().items():
        if n.startswith(("RDATEXT/", "FDATEXT/")):
            out[r.get("TextID") or r.get("TextId") or n] = (r.text or "").strip()
    return out


def _record(root: ET.Element) -> ET.Element:
    if len(root) and local(root[0].tag) in ("RDARecord", "FDARecord") and len(root[0]):
        return root[0][0]
    return root


def names_of(p: Par) -> dict:
    """Names the renderer uses: variables by id, report objects by (section, object), template kinds, members of
    data structures carried in the PAR."""
    names = {"var": {}, "objects": {}, "templates": {}, "members": {}, "controls": {}, "spec_vars": {},
             "spec_owner": {}, "product": ""}
    roots = p.roots()
    texts = _texts(p)
    for n, r in roots.items():
        if n.startswith("GBRLINK/"):
            names["spec_owner"][f"GBRSPEC/{r.get('EventSpecKey')}.xml"] = r.get("FormOrSectionID") or ""
            names["product"] = names["product"] or (r.get("ProductType") or "")
    for n, r in roots.items():
        if n.startswith("GBRSPEC/"):
            own = names["spec_vars"].setdefault(n, {})
            for st in r:
                if local(st.tag) == "GBRVAR":
                    v = st.find(f"{NS}DSOBJVariable")
                    if v is not None:
                        own.setdefault(v.get("idVariable"), st.get("szVariableName"))
                        names["var"].setdefault(v.get("idVariable"), st.get("szVariableName"))
        elif n.startswith("RDASPEC/"):
            el = _record(r)
            if local(el.tag) == "RDAReport":
                if el.get("POTemplate"):
                    names["templates"][el.get("POTemplate")] = "PO"
                if el.get("DSName"):
                    names["templates"][el.get("DSName")] = "RI"
            elif local(el.tag) == "RDAObject":
                txt = texts.get(el.get("TextID") or "")
                d = el.find(f"{ET_NS}Dbref")
                label = txt or (d.get("szDict") if d is not None else "")
                if label:
                    names["objects"].setdefault((el.get("SectionID"), el.get("ObjectID")), label)
        elif n.startswith("FDASPEC/"):
            for el in r.iter():
                if local(el.tag) == "FDAApplication" and el.get("ProcessingOptionTemplate"):
                    names["templates"][el.get("ProcessingOptionTemplate")] = "PO"
        elif n.startswith("DSTMPL/"):
            for el in r.iter():
                if local(el.tag) == "DSTemplateDetail":
                    names["members"][(r.get("DsTemplateName"), el.get("ItemID"))] = el.get("FieldName")
    if p.type == "BSFN":
        for n, r in roots.items():
            if n.startswith("BUSFUNC/") and r.get("szDsTmplName"):
                names["templates"].setdefault(r.get("szDsTmplName"), "BF")
    return names


def names_for(names: dict, spec: str) -> dict:
    """The names for one event rule spec: its own variables first, then those of its form / section, then the
    object-level ones. Application forms number their variables separately, so other forms' variables are left
    out there; report variable ids are unique in the report, so every report variable is known."""
    owner = names.get("spec_owner", {}).get(spec)
    if owner is None and not names.get("spec_vars"):
        return names
    var: dict = {} if names.get("product") == "FDA" else dict(names.get("var", {}))
    for other, vs in names.get("spec_vars", {}).items():
        if names["spec_owner"].get(other) == "":
            var.update(vs)
    for other, vs in names.get("spec_vars", {}).items():
        if owner and names["spec_owner"].get(other) == owner:
            var.update(vs)
    var.update(names.get("spec_vars", {}).get(spec, {}))
    return dict(names, var=var)


# --- semantic model ---------------------------------------------------------------------------------------------
def _describe_el(el: ET.Element, texts: dict) -> str:
    a = el.attrib
    tag = local(el.tag)
    parts = [tag.removeprefix("RDA").removeprefix("FDA")]
    if tag == "RDASection":
        parts.append("S" + a.get("SectionID", "?"))
    elif tag == "FDAForm":
        parts.append(a.get("FormName", "?"))
    parts += [a[k] for k in ("ObjectType", "ControlType") if a.get(k)]
    oid = a.get("ObjectID") or a.get("ObjectId")
    if oid and tag not in ("RDASection", "FDAForm"):
        parts.append(f"#{oid}")
    d = el.find(f"{ET_NS}Dbref")
    if d is not None and d.get("szDict"):
        parts.append((d.get("szTable") + "." if d.get("szTable") else "") + d.get("szDict"))
    for k in ("TextID", "TextId", "FormTitleId", "ColumnTitleId", "ColumnHeaderTextID"):
        if texts.get(a.get(k) or ""):
            parts.append(repr(texts[a[k]]))
            break
    return " ".join(parts)


def _flatten(elem: ET.Element, path: str = "") -> dict[str, str]:
    out = {}
    here = f"{path}/{local(elem.tag)}"
    for k, v in elem.attrib.items():
        out[f"{here}@{k}"] = v
    if elem.text and elem.text.strip():
        out[f"{here}#text"] = elem.text
    counts: dict[str, int] = {}
    for child in elem:
        t = local(child.tag)
        counts[t] = counts.get(t, 0) + 1
        for k, v in _flatten(child, here).items():
            out[f"{here}/{t}[{counts[t]}]" + k[len(f"{here}/{t}"):]] = v
    return out


def _props(el: ET.Element) -> dict[str, str]:
    tag = "/" + local(el.tag)
    return {k[len(tag):] or "@": v for k, v in _flatten(el).items() if "JdeLogFont" not in k}


# generic control records by ControlType -> a record tag with known events
CONTROL_TYPE_KIND = {"PUSHBUTTON": "FDAPushButtonControl", "PC": "FDAParentChild", "COMBOBOX": "FDAComboBox"}
_EXTRA_EVENTS = {"FDAHyperItem": EV.CONTROL_EVENTS["HC"], "FDACheckBoxControl": EV.TOGGLE_EVENTS, "FDARadioButtonControl": EV.TOGGLE_EVENTS,
                 "FDAComboBox": EV.COMBO_EVENTS, "FDAParentChild": EV.TREE_EVENTS}


def _event_names(link: ET.Element, objects: dict) -> tuple[dict, str]:
    owner, oid = link.get("FormOrSectionID") or "", link.get("ObjectID") or "0"
    prod = link.get("ProductType")
    if prod == "FDA":
        if oid != "0":
            tag, _ = objects.get((owner, oid), ("", ""))
            table = _EXTRA_EVENTS.get(tag) or EV.CONTROL_EVENTS.get(EV.CONTROL_KIND.get(tag, ""), {})
            return EV.names(table), "control"
        return EV.names(EV.FORM_EVENTS) | {"65535": "variables"}, "form"
    if prod == "TER":
        return EV.names(EV.TABLE_EVENTS), "table"
    if prod == "RDA":
        return EV.names(EV.REPORT_EVENTS) | {"65535": "variables"}, "report"
    return {}, "object"


def events(p: Par, names: dict | None = None) -> list[dict]:
    """[{"key", "owner", "event", "lines"}] for every event rule spec of the PAR (linked, NER or unlinked)."""
    names = names if names is not None else names_of(p)
    roots = p.roots()
    texts = _texts(p)
    owners, objects = {}, {}
    for n, r in roots.items():
        if n.startswith(("RDASPEC/", "FDASPEC/")):
            el = _record(r)
            tag = local(el.tag)
            if tag == "RDASection":
                sid = "S" + el.get("SectionID", "?")
                t = texts.get(el.get("TextID") or "")
                owners[sid] = f"{sid} {t!r}" if t else sid
            elif tag in ("FDAForm", "FDASubForm"):
                form = el.get("FormName", "")
                t = texts.get(el.get("FormTitleId") or el.get("TextId") or "")
                owners[form] = f"{form} {t!r}" if t else form
            elif el.get("FormName") and (el.get("ObjectId") or el.get("ObjectID")):
                kind = CONTROL_TYPE_KIND.get(el.get("ControlType") or "", tag) if tag in (
                    "FDAControl", "FDAGridControl") else tag
                objects[(el.get("FormName"), el.get("ObjectId") or el.get("ObjectID"))] = (kind, _describe_el(el, texts))
    out, linked = [], set()
    for n, r in sorted(roots.items()):
        if not n.startswith("GBRLINK/"):
            continue
        spec = f"GBRSPEC/{r.get('EventSpecKey')}.xml"
        linked.add(spec)
        lines = render_er(roots[spec], names_for(names, spec)) if spec in roots else ["<missing event rule spec>"]
        evnames, kind = _event_names(r, objects)
        owner, ev, oid = r.get("FormOrSectionID") or "", r.get("EventID") or "", r.get("ObjectID") or "0"
        if kind == "control":
            where = f"{owners.get(owner, owner)} {objects.get((owner, oid), ('', 'object ' + oid))[1]}"
        elif kind == "table":
            where = "Table"
        else:
            where = owners.get(owner, owner) or ("Report" if kind == "report" else owner or "Object")
        key = "ER " + re.sub(rf"\b{re.escape(p.object)}\b", "*", n) if p.object else "ER " + n
        out.append({"key": key, "owner": where, "event": evnames.get(ev, f"event {ev}"), "event_id": ev,
                    "spec": spec, "lines": lines})
    fn_by_key = {}
    if "F9862.xml" in p.members:
        for row in re.findall(r"<row>.*?</row>", p.text("F9862.xml"), re.S):
            k = get_col(row, "SIEVSK")
            if k:
                fn_by_key[f"GBRSPEC/{k}.xml"] = get_col(row, "SIFCTNM")
    for n, r in sorted(roots.items()):
        if n.startswith("GBRSPEC/") and n not in linked:
            fn = fn_by_key.get(n)
            out.append({"key": f"ER function {fn}" if fn else "ER " + n, "owner": fn or "unlinked",
                        "event": "named event rule" if fn else PurePosixPath(n).stem, "event_id": "",
                        "spec": n, "lines": render_er(r, names_for(names, n))})
    return out


def semantic_model(p: Par) -> dict[str, tuple[str, list[str]]]:
    """{stable key: (label, lines)}: keys do not depend on event GUIDs or on the object name, so a rebuilt,
    re-saved or cloned object compares against its source."""
    obj = p.object
    norm = (lambda n: re.sub(rf"\b{re.escape(obj)}\b", "*", n)) if obj else (lambda n: n)
    items: dict[str, tuple[str, list[str]]] = {}
    for e in events(p):
        items[e["key"]] = (f"ER {e['owner']} :: {e['event']}", e["lines"])
    roots = p.roots()
    texts = _texts(p)
    owners = {}
    for n, r in roots.items():
        if n.startswith("RDASPEC/") and local(_record(r).tag) == "RDASection":
            el = _record(r)
            t = texts.get(el.get("TextID") or "")
            owners["S" + el.get("SectionID", "?")] = f"S{el.get('SectionID')} {t!r}" if t else "S" + el.get("SectionID", "?")
    for n, r in roots.items():
        if n.startswith(("GBRLINK/", "GBRSPEC/")):
            continue
        if n.startswith(("RDATEXT/", "FDATEXT/")):
            tid = r.get("TextID") or r.get("TextId") or n
            items[f"TEXT {int(tid):08d}" if tid.isdigit() else "TEXT " + norm(n)] = (f"text {tid}", [r.text or ""])
        elif n.startswith(("RDASPEC/", "FDASPEC/")):
            el = _record(r)
            parts = PurePosixPath(n).stem.split(".")
            rec = parts[2:] if n.startswith("RDASPEC/") else parts[1:]
            owner = f"S{rec[1]}" if n.startswith("RDASPEC/") and len(rec) > 1 else (rec[1] if len(rec) > 1 else "")
            where = owners.get(owner, owner) if rec and rec[0] not in ("1", "2") else ""
            items["SPEC " + norm(n)] = (f"{where} {_describe_el(el, texts)}".strip(),
                                        sorted(f"{k} = {v}" for k, v in _props(el).items()))
        else:
            if local(r.tag) == "table":
                props = [f"{c.get('name')} = {c.text or ''}" for c in r.iter() if local(c.tag) == "col"
                         and not (c.get("name") or "").endswith(("JDEVERS", "MRGMOD", "MRGOPT", "FFU1", "FFU2",
                                                                 "CRTU", "UPMJ", "TDAY"))]
            else:
                props = [f"{k} = {v}" for k, v in _props(_record(r)).items()]
            items["FILE " + norm(n)] = (norm(n), sorted(props))
    for n in p.members:
        if n.startswith(("source", "include")):
            items["SRC " + norm(n)] = (n, p.members[n].decode("utf-8", "replace").replace("\r\n", "\n").split("\n"))
    return items


GROUPS = {"ER": "Event rules", "SPEC": "Specs (layout and properties)", "TEXT": "Texts", "FILE": "Other spec files",
          "SRC": "Source and headers"}


def diff(before: bytes, after: bytes, brief: bool = False) -> str:
    """Readable change review of two PARs of one object (or a clone and its source)."""
    pa, pb = read(before), read(after)
    ma, mb = semantic_model(pa), semantic_model(pb)
    added = [k for k in mb if k not in ma]
    removed = [k for k in ma if k not in mb]
    changed = [k for k in ma if k in mb and ma[k][1] != mb[k][1]]
    out = [f"{pa.object or 'before'} ({pa.type}) -> {pb.object or 'after'} ({pb.type}): "
           f"{len(added)} added, {len(removed)} removed, {len(changed)} changed"]

    def order(k):
        g = k.split(" ", 1)[0]
        return list(GROUPS).index(g), "" if g == "TEXT" else (mb.get(k) or ma.get(k))[0], k

    for g, title in GROUPS.items():
        keys = sorted((k for k in added + removed + changed if k.startswith(g + " ")), key=order)
        if not keys:
            continue
        out.append(f"=== {title}")
        for k in keys:
            if k in added:
                label, lines = mb[k]
                out.append(f"+ {label}" + (f"  (new, {len(lines)} lines)" if g in ("ER", "SRC") else ""))
                if not brief:
                    if g == "TEXT":
                        out.append(f"      {lines[0]!r}")
                    elif g != "SRC":
                        out += [f"      + {ln}" for ln in lines]
            elif k in removed:
                label, lines = ma[k]
                out.append(f"- {label}" + (f"  (removed, {len(lines)} lines)" if g in ("ER", "SRC") else ""))
                if not brief and g == "TEXT":
                    out.append(f"      {lines[0]!r}")
            else:
                out.append(f"~ {mb[k][0]}")
                if brief:
                    continue
                if g == "TEXT":
                    out.append(f"      {ma[k][1][0]!r} -> {mb[k][1][0]!r}")
                elif g in ("ER", "SRC"):
                    out += ["      " + ln for ln in difflib.unified_diff(ma[k][1], mb[k][1], lineterm="", n=1)
                            if not ln.startswith(("---", "+++"))]
                else:
                    xa = dict(x.split(" = ", 1) for x in ma[k][1])
                    xb = dict(x.split(" = ", 1) for x in mb[k][1])
                    for prop in sorted(set(xa) | set(xb)):
                        if xa.get(prop) != xb.get(prop):
                            out.append(f"      {prop}: {xa.get(prop)!r} -> {xb.get(prop)!r}")
    return "\n".join(out)


# --- describe ---------------------------------------------------------------------------------------------------
def _rows(root: ET.Element) -> dict:
    return {c.get("name"): (c.text or "").strip() for c in root.iter() if local(c.tag) == "col"}


def describe(par: bytes) -> dict:
    """{"object", "type", "description", "summary": [lines], "events": [{"owner", "event", "lines"}], ...} with
    per-type details: sections (UBE), forms (APPL), columns / indexes (TBLE), view (BSVW), members (DSTR / GT),
    functions (BSFN / NER)."""
    p = read(par)
    names = names_of(p)
    roots = p.roots()
    texts = _texts(p)
    desc = p.description or (get_col(p.text("F9860.xml"), "SIMD") if "F9860.xml" in p.members else "")
    res: dict = {"object": p.object, "type": p.type, "description": desc, "summary": [],
                 "files": {"members": list(p.members), "specs": len(p.specs)}}
    summ = res["summary"]
    folders: dict[str, int] = {}
    for n in p.specs:
        folders[n.split("/")[0]] = folders.get(n.split("/")[0], 0) + 1
    summ.append(f"{p.type} {p.object}: {desc}".strip())
    summ.append("spec files: " + ", ".join(f"{k} {v}" for k, v in sorted(folders.items())))
    if "F9860.xml" in p.members:
        f = p.text("F9860.xml")
        extra = [f"{label} {get_col(f, c)}" for c, label in (("SISY", "system code"), ("SIPARDLL", "DLL"),
                                                              ("SIMID1", "PO template"), ("SIPFX", "prefix"))
                 if get_col(f, c)]
        if extra:
            summ.append(", ".join(extra))
    if p.type == "UBE":
        _describe_ube(p, roots, texts, res, names)
    elif p.type == "APPL":
        _describe_appl(roots, texts, res)
    elif p.type == "TBLE":
        from .layouts import tables
        t = tables(p.specs, p.members).get(p.object)
        if t:
            res["columns"] = [c["alias"] for c in t["columns"]]
            res["indexes"] = {str(k): v for k, v in t["indexes"].items()}
            summ.append(f"{len(t['columns'])} columns: {', '.join(res['columns'])}")
            for k, keys in t["indexes"].items():
                info = t.get("index_info", {}).get(k, {})
                summ.append(f"index {k} {info.get('name', '')}{' (primary)' if info.get('primary') else ''}: "
                            + ", ".join(keys))
    elif p.type == "BSVW":
        from .layouts import views
        v = views(p.specs).get(p.object)
        if v:
            res["view"] = {k: v[k] for k in ("tables", "primary_table", "primary_keys", "joins", "distinct")}
            res["columns"] = [f"{c['table']}.{c['alias']}" for c in v["columns"]]
            summ.append(f"tables {', '.join(t['table'] for t in v['tables'])}; {len(v['columns'])} columns"
                        + (", distinct" if v["distinct"] else ""))
            summ += [f"join {j['left']} {j['type']} {j['right']}" for j in v["joins"]]
    elif p.type in ("DSTR", "GT"):
        from .layouts import data_structures
        for name, d in data_structures(p.specs).items():
            res.setdefault("members", []).extend(d["members"])
            summ.append(f"{name} ({d['type']}): " + ", ".join(
                f"{m['item_id']} {m['name']} ({m['alias']}{', ' + m['io'] if d['type'] == 'BSFN' else ''})"
                for m in d["members"]))
        po = {}
        for n, r in roots.items():
            if n.startswith("POTEXT/"):
                row = _rows(r)
                if row.get("PTPOTP") == "1":
                    po[int(row.get("PTSQNUM") or 0)] = (row.get("PTPOTX") or "").replace("\r", "")
        if po:
            res["texts"] = [po[k] for k in sorted(po)]
    elif p.type == "BSFN":
        fns = []
        for n, r in roots.items():
            if n.startswith("BUSFUNC/"):
                fns.append({"function": r.get("szFcnName"), "ds": r.get("szDsTmplName"),
                            "dll": r.get("szSourceFileName"), "description": r.get("szFcnBriefDesc")})
        res["functions"] = fns
        lang = get_col(p.text("F9860.xml"), "SISRCLNG") if "F9860.xml" in p.members else ""
        res["language"] = lang or "C"
        summ += [f"function {f['function']}({f['ds']}) in {f['dll']}: {f['description']}" for f in fns]
        src = [n for n in p.members if n.startswith(("source", "include"))]
        if src:
            summ.append("source files: " + ", ".join(src))
    evs = events(p, names)
    res["events"] = [{"owner": e["owner"], "event": e["event"], "lines": e["lines"]} for e in evs]
    if evs:
        summ.append(f"{len(evs)} event rule specs, {sum(len(e['lines']) for e in evs)} lines")
    res["event_rules"] = "\n".join(
        f"===== {e['owner']} :: {e['event']}\n" + "\n".join("  " + ln for ln in e["lines"]) for e in evs)
    return res


COMP = {None: "=", "NOT_EQ": "!=", "GR": ">", "LE": "<", "GR_OR_EQ": ">=", "LE_OR_EQ": "<="}


def _describe_ube(p: Par, roots: dict, texts: dict, res: dict, names: dict) -> None:
    sections, objects, sorts, selects, report = {}, {}, {}, {}, None
    for n, r in roots.items():
        if not n.startswith("RDASPEC/"):
            continue
        el = _record(r)
        tag = local(el.tag)
        sid = el.get("SectionID")
        if tag == "RDAReport":
            report = el
        elif tag == "RDASection":
            sections[int(sid)] = el
        elif tag == "RDAObject":
            objects.setdefault(int(sid), []).append(el)
        elif tag == "RDASort" and el.find(f"{ET_NS}Dbref") is not None:
            sorts.setdefault(int(sid), []).append(el)
        elif tag == "RDASelect":
            selects[int(sid)] = el
    out = []
    for sid, s in sorted(sections.items(), key=lambda kv: int(kv[1].get("TopCoordinate") or 0)):
        title = texts.get(s.get("TextID") or "", "")
        objs = sorted(objects.get(sid, []), key=lambda e: (int(e.get("SequenceID") or 0),
                                                           int(e.get("ObjectSequence") or 0)))
        cols = []
        for e in objs:
            if e.get("ObjectSequence") not in (None, "0"):
                continue
            d = e.find(f"{ET_NS}Dbref")
            label = texts.get(e.get("TextID") or "") or (_dbref(d) if d is not None else e.get("ObjectType", ""))
            vis = "" if int(e.get("PropertyFlags") or 0) & 1 else " (hidden)"
            tot = f" {e.get('TotalType')} of S{e.get('SourceSectionID')}#{e.get('SourceObjectID')}" if e.get(
                "SourceObjectID") else ""
            cols.append(f"#{e.get('ObjectID')} {e.get('ObjectType')} {label}{tot}{vis}")
        srt = [_dbref(x) + (" (level break)" if x.get("PropertyFlags") == "1" else "")
               for x in sorted(sorts.get(sid, []), key=lambda x: int(x.get("ObjectID") or 0))]
        sel = selects.get(sid)
        nodes = []
        if sel is not None:
            for node in sel.iter(f"{NS}CRE_NODE"):
                op = COMP.get(node.get("eCompType"), node.get("eCompType"))
                nodes.append(f"{operand(_first(node.find(f'{NS}zSubject')), names)} {op} "
                             f"{operand(_first(node.find(f'{NS}zPredicate')), names)}"
                             + (" Or" if node.get("logicOp") == "OR" else ""))
        flags = []
        if (int(s.get("StyleFlags") or 0)) & 1:
            flags.append("conditional")
        if s.get("ParentSectionID"):
            flags.append(f"child of S{s.get('ParentSectionID')}")
        out.append({"id": sid, "type": s.get("SectionType"), "title": title, "view": s.get("ViewName"),
                    "flags": flags, "objects": cols, "sort": srt, "data_selection": nodes})
    res["sections"] = out
    for s in out:
        res["summary"].append(f"S{s['id']} {s['type']} {s['title']!r}" + (f" view {s['view']}" if s["view"] else "")
                              + (f" [{', '.join(s['flags'])}]" if s["flags"] else "")
                              + f": {len(s['objects'])} objects"
                              + (f"; sort {', '.join(s['sort'])}" if s["sort"] else "")
                              + (f"; selection {' '.join(s['data_selection'])}" if s["data_selection"] else ""))
    if report is not None:
        if report.get("POTemplate"):
            res["summary"].append(f"processing options: {report.get('POTemplate')}")
        if report.get("DSName"):
            res["summary"].append(f"report interconnect: {report.get('DSName')}")


def _describe_appl(roots: dict, texts: dict, res: dict) -> None:
    forms = {}
    for n, r in roots.items():
        if not n.startswith("FDASPEC/"):
            continue
        for el in r.iter():
            tag = local(el.tag)
            if tag in ("FDAForm", "FDASubForm"):
                f = forms.setdefault(el.get("FormName"), {"form": el.get("FormName"), "kind": "", "title": "",
                                                          "view": None, "controls": 0})
                f.update(kind=tag.removeprefix("FDA"),
                         title=texts.get(el.get("FormTitleId") or el.get("TextId") or "", ""),
                         view=el.get("BusinessViewName") or el.get("BusinessView") or el.get("ViewName"))
                if el.get("FormType"):
                    f["form_type"] = el.get("FormType")
            elif el.get("FormName") and (el.get("ObjectId") or el.get("ObjectID")) and tag.endswith(("Control", "Column")):
                forms.setdefault(el.get("FormName"), {"form": el.get("FormName"), "kind": "", "title": "",
                                                      "view": None, "controls": 0})["controls"] += 1
    res["forms"] = sorted(forms.values(), key=lambda f: f["form"] or "")
    res["summary"] += [f"form {f['form']} {f['title']!r}" + (f" view {f['view']}" if f["view"] else "")
                       + f": {f['controls']} controls" for f in res["forms"]]
