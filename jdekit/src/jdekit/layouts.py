"""Layouts of existing objects from their exported specs (the runner's jde_spec_export: spec XML in PAR layout).

from_export(par) -> {"tables": {...}, "views": {...}, "ds": {...}} in the SpecProvider shapes of specs.py:
  tables  from DDTABL / DDCLMN / DDKEYH / DDKEYD rows (F98710-F98713): columns in TDPSEQ order (seq = TDPSEQ - 1),
          prefix from TDSQLC, indexes from TLCMPI order; column types from include/<table>.h when the export
          carries it, else from the dd callable, else None (lookup fills them from the data dictionary)
  views   from BUSVIEW/<view>.xml: tables, columns in nSeq order (hidden columns last), primary table, primary
          keys (DbrefCollection), joins and distinct flag
  ds      from DSTMPL/<name>.xml (business function, processing option, media object, report interconnect and
          form data structures): members in ItemID order with type (field name prefix, else dd), string length
          (from LengthInVersData), required and io
The spec XML may be stored with or without namespace declarations; element names are matched without them.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from . import datatypes as T
from .par import local, read

HEADER_MEMBER = re.compile(r"^\s+(\w+)\s+(\w+)(\[(\d+)\])?;\s+/\* (\d+) to (\d+) \*/")
C_ER = {"MATH_NUMERIC": T.MATH, "JDEDATE": T.DATE, "JDEUTIME": T.UTIME, "ID": T.ID, "int": T.INT}


def _rows(root: ET.Element) -> dict[str, str]:
    """{column name: text} of a <table><row><col name=..> spec row."""
    out = {}
    for el in root.iter():
        if local(el.tag) == "col" and el.get("name"):
            out[el.get("name")] = (el.text or "")
    return out


def _int(v, default=None):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _header_types(text: str) -> dict[str, tuple[str, int | None]]:
    """{alias: (type, length)} from a table header: NID macro before each row struct member."""
    out, nid, in_key = {}, None, False
    for ln in text.splitlines():
        if re.match(r"\s*#define ID_\w+\s+\d+L?\s*$", ln):
            in_key = True
        m = re.match(r'#define NID_\w+\s+_J\("([^"]+)"\)', ln)
        if m and not in_key:
            nid = m.group(1)
            continue
        m = HEADER_MEMBER.match(ln)
        if m and nid and not in_key:
            ctype, arr = m.group(1), m.group(4)
            if ctype == "JCHAR":
                out[nid] = (T.STRING, int(arr) - 1) if arr else (T.CHAR, 1)
            elif ctype in C_ER:
                out[nid] = (C_ER[ctype], None)
            nid = None
    return out


def _dd_type(dd, alias: str) -> tuple[str | None, int | None, int]:
    if dd is None:
        return None, None, 0
    try:
        d = dd(alias)
    except Exception:  # noqa: BLE001  (a failing lookup leaves the type open)
        d = None
    if not d:
        return None, None, 0
    typ = T.er_type(d.get("type") or d.get("data_type") or d.get("evdt"))
    return typ, _int(d.get("length", d.get("size"))), _int(d.get("decimals"), 0)


def tables(specs: dict, members: dict, dd=None) -> dict:
    cols: dict[str, list] = {}
    keyh: dict[str, dict] = {}
    keyd: dict[str, dict] = {}
    for n, data in specs.items():
        folder = n.split("/")[0]
        if folder not in ("DDTABL", "DDCLMN", "DDKEYH", "DDKEYD"):
            continue
        try:
            r = _rows(ET.fromstring(data))
        except ET.ParseError:
            continue
        if folder == "DDTABL":
            cols.setdefault(r.get("THOBNM", "").strip(), [])
        elif folder == "DDCLMN":
            t = r.get("TDOBNM", "").strip()
            cols.setdefault(t, []).append((_int(r.get("TDPSEQ"), 0), r.get("TDOBND", "").strip(),
                                           r.get("TDSQLC", "").strip()))
        elif folder == "DDKEYH":
            t = r.get("TPOBNM", "").strip()
            keyh.setdefault(t, {})[_int(r.get("TPINID"), 0)] = {
                "name": r.get("TPDESC", "").strip(), "primary": r.get("TPPRMF", "").strip() == "1",
                "unique": r.get("TPUNIQ", "").strip() == "1"}
        else:
            t = r.get("TLOBNM", "").strip()
            keyd.setdefault(t, {}).setdefault(_int(r.get("TLINID"), 0), []).append(
                (_int(r.get("TLCMPI"), 0), r.get("TLOBND", "").strip(), r.get("TLSRTO", "A").strip() or "A"))
    out = {}
    for t, cl in cols.items():
        if not t:
            continue
        hdr = {}
        for name in (f"include64/{t}.h", f"include/{t}.h", f"include64/{t.lower()}.h", f"include/{t.lower()}.h"):
            if name in members:
                hdr = _header_types(members[name].decode("utf-8", "replace"))
                break
        prefix = ""
        columns = []
        for pseq, alias, sqlc in sorted(cl):
            if not prefix and sqlc.endswith(alias) and len(sqlc) > len(alias):
                prefix = sqlc[: len(sqlc) - len(alias)]
            typ, length = hdr.get(alias, (None, None))
            dec = 0
            dtyp, dlen, ddec = _dd_type(dd, alias)
            typ, dec = typ or dtyp, ddec
            length = length or dlen
            columns.append({"alias": alias, "seq": pseq - 1, "type": typ, "length": length, "decimals": dec})
        indexes, names, primary = {}, {}, None
        for iid, keys in sorted(keyd.get(t, {}).items()):
            indexes[iid] = [a + (" D" if o == "D" else "") for _, a, o in sorted(keys)]
        for iid, h in sorted(keyh.get(t, {}).items()):
            indexes.setdefault(iid, [])
            names[iid] = h
            if h["primary"] and primary is None:
                primary = iid
        out[t] = {"name": t, "prefix": prefix, "columns": columns, "indexes": indexes,
                  "primary_index": primary or (min(indexes) if indexes else 1),
                  "index_info": {k: v for k, v in names.items()}}
    return out


def views(specs: dict, dd=None) -> dict:
    out = {}
    for n, data in specs.items():
        if not n.startswith("BUSVIEW/"):
            continue
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            continue
        name = root.get("szView") or n.split("/")[-1].rsplit(".", 1)[0]
        tbls, cols, keys, joins = [], [], [], []
        for el in root.iter():
            tag = local(el.tag)
            if tag == "Bob_Table":
                tbls.append({"table": el.get("szTable", ""), "instance": _int(el.get("idInstance"), 0),
                             **({"primary_index": _int(el.get("idPrimaryIndex"))} if el.get("idPrimaryIndex") else {})})
            elif tag == "Bob_Column":
                a = el.get("szDict", "")
                typ, length, dec = _dd_type(dd, a)
                cols.append((_int(el.get("nSeq"), 65535), {
                    "table": el.get("szTable", ""), "instance": _int(el.get("idInstance"), 0), "alias": a,
                    "type": typ, "length": length, "decimals": dec,
                    **({"hidden": True} if _int(el.get("nSeq")) == 65535 else {})}))
            elif tag == "DbrefCollection":
                keys += [d.get("szDict", "") for d in el if local(d.tag) == "Dbref"]
            elif tag == "Bob_Join":
                joins.append({"left": f"{el.get('szFTable')}.{el.get('szFDict')}",
                              "right": f"{el.get('szPTable')}.{el.get('szPDict')}",
                              "type": {"1": "left", "2": "right"}.get(el.get("chType") or "", "simple")})
        out[name] = {"name": name, "tables": tbls, "columns": [c for _, c in sorted(cols, key=lambda x: x[0])],
                     "primary_table": root.get("szTable", tbls[0]["table"] if tbls else ""),
                     "primary_keys": keys, "joins": joins, "distinct": root.get("nType") == "2",
                     "description": root.get("szDescription", "")}
    return out


TEMPLATE_TYPES = {"1": "FORM", "2": "PO", "3": "BSFN", "4": "REPORT", "5": "MEDIA_OBJECT", "6": "RDA", "7": "SUBFORM"}


def data_structures(specs: dict, dd=None) -> dict:
    out = {}
    for n, data in specs.items():
        if not n.startswith("DSTMPL/"):
            continue
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            continue
        name = root.get("DsTemplateName") or n.split("/")[-1].rsplit(".", 1)[0]
        members = []
        for el in root.iter():
            if local(el.tag) != "DSTemplateDetail":
                continue
            field, alias = el.get("FieldName", ""), el.get("DDAlias", "")
            typ = T.type_from_field(field)
            dtyp, dlen, ddec = _dd_type(dd, alias)
            typ = typ or dtyp
            vlen = _int(el.get("LengthInVersData"))
            length = (vlen // 2 - 1) if typ == T.STRING and vlen else dlen
            members.append({"name": field, "alias": alias, "item_id": _int(el.get("ItemID"), 0), "type": typ,
                            "length": length, "decimals": ddec,
                            "required": (el.get("Required") or "").lower() == "true",
                            "io": el.get("IOType") or "BOTH", "display_seq": _int(el.get("DisplaySequence"), 0)})
        members.sort(key=lambda m: m["item_id"])
        ttype = root.get("TemplateType", "")
        out[name] = {"name": name, "type": TEMPLATE_TYPES.get(ttype, ttype),
                     "description": root.get("FullTemplateName", ""), "members": members}
    return out


def from_export(par: bytes, dd=None) -> dict:
    """Layouts of the tables, views and data structures in an exported PAR. dd: optional callable alias ->
    data dictionary item ({"type"/"data_type", "length"/"size", "decimals"}) to fill column types."""
    p = read(par)
    return {"tables": tables(p.specs, p.members, dd), "views": views(p.specs, dd),
            "ds": data_structures(p.specs, dd)}
