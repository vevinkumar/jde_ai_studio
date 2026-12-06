"""Business view (BSVW) generator.

specs.zip holds BUSVIEW/<view>.xml: <BSVW szView szTable [nType="2" = SELECT DISTINCT]>, Bob_TableCollection
(idPrimaryIndex on the primary table), DbrefCollection (the key columns of that index), Bob_ColumnCollection
(nSeq = view order; iFlags="1" = key column of its table's index 1 / of the primary index), Bob_JoinCollection
(Bob_Join chType 1 = left outer, 2 = right outer, absent = simple). The PAR also carries include/BV<name>.h
(identical in include64).
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from .. import lookup
from ..errors import BuildError
from ..par import NS_ATTRS, Entry, f9860_row, f9861_row, manifest_xml, stamp_from, zip_bytes
from . import common

JOIN_TYPES = {"simple": None, "left": "1", "right": "2"}
C_SIZES = {"JCHAR": 2, "MATH_NUMERIC": 50, "JDEDATE": 6, "JDEUTIME": 16, "ID": 4, "int": 4}

HELP = """Kind "view": a new business view (OMW type BSVW) over one or more tables.

Definition:
  "name"           V + up to 9 characters, e.g. V55DEMO1
  "description"    max 60 characters
  "tables"         ["F55DEMO1", "F0006"]: the first one is the primary table; each table once
  "columns"        ["F55DEMO1.MCU", "F55DEMO1.DL01", "F0006.CO"] in view order
  "joins"          [{"left": "F55DEMO1.MCU", "right": "F0006.MCU", "type": "simple" | "left" | "right"}]
                   one entry per column pair, operator "="; "left" keeps every row of the left table (SQL LEFT
                   OUTER JOIN), "right" every row of the right table; every table must be joined
  "primary_index"  index of the primary table (default 1; for a distinct view the first index whose keys are
                   all view columns)
  "distinct"       true = SELECT DISTINCT over the view columns plus the primary index keys
""" + common.COMMON_KEYS + """
Table layouts (columns, indexes, column prefix) come from the system or from new_objects.tables.
Example:
  {"name": "V55DEMO1", "description": "Demo Status with Business Unit", "tables": ["F55DEMO1", "F0006"],
   "columns": ["F55DEMO1.MCU", "F55DEMO1.DL01", "F55DEMO1.AMT", "F0006.CO"],
   "joins": [{"left": "F55DEMO1.MCU", "right": "F0006.MCU", "type": "left"}]}
"""


class _Table:
    """Columns {dd: (C type, member name, array suffix, byte size)} and index keys {n: [dd]} of a table."""

    def __init__(self, specs, name: str, warnings: list):
        lay = lookup.table_layout(specs, name)
        self.name, self.keys, self.cols = name, lay.indexes, {}
        pfx = lay.prefix
        if not pfx:
            warnings.append(f"{name}: column prefix unknown - header member names use 'xx'")
            pfx = "xx"
        for alias, (_, typ, length, _) in sorted(lay.cols.items(), key=lambda kv: kv[1][0]):
            ctype = T.C_TYPES[typ]
            arr = f"[{length + 1}]" if typ == T.STRING else ""
            if typ == T.STRING and not length:
                raise BuildError(f"{name}.{alias}: String column without length")
            size = 2 * (length + 1) if typ == T.STRING else C_SIZES[ctype]
            self.cols[alias] = (ctype, f"{pfx.lower()}{T.c_name(alias).lower()}", arr, size, typ, length)


def _ref(s: str, tables: dict, what: str) -> tuple[str, str]:
    t, _, dd = str(s).upper().partition(".")
    if t not in tables:
        raise BuildError(f"{what} {s}: table {t} is not in 'tables'")
    if dd not in tables[t].cols:
        raise BuildError(f"{what} {s}: {dd} is not a column of {t}")
    return t, dd


def resolve(defn: dict, specs, warnings: list) -> tuple[dict, dict]:
    d = dict(defn)
    v = d["name"] = lookup.check_name("view", defn.get("name"), "V55DEMO1")
    common.text(defn, "description", v, 60)
    names = [str(t).upper() for t in defn.get("tables") or []]
    if not names or len(set(names)) != len(names):
        raise BuildError(f"{v}: tables: non-empty, each table once (self joins are not supported)")
    d["tables"] = names
    tables = {t: _Table(specs, t, warnings) for t in names}
    prim = tables[names[0]]
    cols = [_ref(c, tables, "column") for c in defn.get("columns") or []]
    if not cols:
        raise BuildError(f"{v}: columns are required")
    if len(set(cols)) != len(cols):
        raise BuildError(f"{v}: duplicate column")
    d["columns"] = [f"{t}.{dd}" for t, dd in cols]
    if defn.get("distinct"):
        sel = {dd for t, dd in cols if t == prim.name}
        fits = [n for n in sorted(prim.keys) if set(prim.keys[n]) <= sel]
        if "primary_index" not in defn and fits:
            d["primary_index"] = fits[0]
        if d.get("primary_index", 1) not in fits:
            warnings.append(f"distinct view, but the keys of {prim.name} index {d.get('primary_index', 1)} are not "
                            "all view columns, so DISTINCT includes them" + ("" if fits else " (no index fits)"))
    d["primary_index"] = int(d.get("primary_index", 1))
    if d["primary_index"] not in prim.keys:
        raise BuildError(f"{v}: primary_index {d['primary_index']}: no such index on {prim.name}")
    joined = {names[0]}
    joins = []
    for j in defn.get("joins") or []:
        lt, ld = _ref(j.get("left"), tables, "join")
        rt, rd = _ref(j.get("right"), tables, "join")
        if lt == rt:
            raise BuildError(f"{v}: join {j}: both sides in the same table")
        if j.get("type", "simple") not in JOIN_TYPES:
            raise BuildError(f"{v}: join type must be one of {', '.join(JOIN_TYPES)}")
        joined |= {lt, rt}
        joins.append({"left": f"{lt}.{ld}", "right": f"{rt}.{rd}", "type": j.get("type", "simple")})
    if len(tables) > 1 and joined != set(tables):
        raise BuildError(f"{v}: tables without a join: {', '.join(sorted(set(tables) - joined))}")
    d["joins"] = joins
    return d, tables


def spec_xml(d: dict, tables: dict) -> str:
    v, prim = d["name"], d["tables"][0]
    pidx = d["primary_index"]
    ntype = ' nType="2"' if d.get("distinct") else ""
    out = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><BSVW szView="{v}"{ntype} szTable="{prim}" '
           f'szDescription="{escape(d["description"], {chr(34): "&quot;"})}" '
           f'szSystemCode="{common.system_code(d)}" szBusinessViewUse="300" {NS_ATTRS}><Bob_TableCollection>']
    for t in d["tables"]:
        out.append(f'<Bob_Table idPrimaryIndex="{pidx}" szTable="{t}"/>' if t == prim else f'<Bob_Table szTable="{t}"/>')
    out.append("</Bob_TableCollection><DbrefCollection>")
    out += [f'<et:Dbref szTable="{prim}" szDict="{dd}"/>' for dd in tables[prim].keys[pidx]]
    out.append("</DbrefCollection><Bob_ColumnCollection>")
    for n, c in enumerate(d["columns"]):
        t, dd = c.split(".")
        key = dd in tables[t].keys.get(pidx if t == prim else 1, [])
        flag = 'iFlags="1" ' if key else ""
        out.append(f'<Bob_Column {flag}nSeq="{n}" szTable="{t}" szDict="{dd}"/>')
    out.append("</Bob_ColumnCollection>")
    if d["joins"]:
        out.append("<Bob_JoinCollection>")
        for j in d["joins"]:
            (lt, ld), (rt, rd) = j["left"].split("."), j["right"].split(".")
            ct = JOIN_TYPES[j["type"]]
            ctype = f'chType="{ct}" ' if ct else ""
            out.append(f'<Bob_Join {ctype}szFTable="{lt}" szFDict="{ld}" szPTable="{rt}" szPDict="{rd}"/>')
        out.append("</Bob_JoinCollection>")
    out.append("</BSVW>")
    return "".join(out)


def header(d: dict, tables: dict, today) -> bytes:
    v = d["name"]
    bv = "B" + v
    out = ["/**", " * Business View Structure Definition", f" * For view - {v}", " *", " * Copyright Oracle USA", " *",
           " * This is a JDEdwards EnterpriseOne generated file.", " * Do not modify this file.",
           " * Only re-generate with the appropriate tool.",
           f" * Generation Date : {today.month}/{today.day}/{today.year}", " */", "",
           f"#define DATA_VERSION_{v} 1", f'#define ID_{bv} _J("{v}")', f'#define STABLENAME_{bv} _J("{bv}")', "",
           f"#ifndef __{v}__", f"#define __{v}__", "", f"/* Business View Structure for : {v} */",
           f"typedef struct tag{bv}", "{"]
    off, seen = 0, set()
    for c in d["columns"]:
        t, dd = c.split(".")
        ctype, member, arr, size = tables[t].cols[dd][:4]
        nid = f'#define NID_{T.c_name(dd)} _J("{dd}")'
        out.append(f"/* {nid} */" if dd in seen else nid)
        seen.add(dd)
        out.append(f"  {ctype:<15}{member + arr + ';':<26}/* {off} to {off + size - 1} */")
        off += size
    out += [f"}} {bv} , *LP{bv};", "", f"#endif /* __{v}__ */", ""]
    return "\r\n".join(out).encode("utf-8")


def layout_of(defn: dict, specs) -> dict:
    """SpecProvider view shape of a view definition."""
    d, tables = resolve(defn, specs, [])
    cols = []
    for c in d["columns"]:
        t, dd = c.split(".")
        cols.append({"table": t, "instance": 0, "alias": dd, "type": tables[t].cols[dd][4],
                     "length": tables[t].cols[dd][5], "decimals": 0})
    prim = d["tables"][0]
    return {"name": d["name"], "tables": [{"table": t, "instance": 0} for t in d["tables"]], "columns": cols,
            "primary_table": prim, "primary_keys": list(tables[prim].keys[d["primary_index"]])}


@api.register("view", "new business view: name V55..., description, tables, columns [T.DD], joins, distinct", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    warnings: list = []
    d, tables = resolve(defn, specs, warnings)
    v, desc, sy = d["name"], d["description"], common.system_code(defn)
    st = stamp_from(defn)
    inner = zip_bytes([Entry(f"BUSVIEW/{v}.xml", spec_xml(d, tables).encode("utf-8"), st.zip_time)])
    bv = "B" + v
    h = header(d, tables, st.now.date())
    manifest = manifest_xml("BSVW", v, desc, [f"include\\{bv}.h", f"include64\\{bv}.h", "specs.zip", "F9860.xml",
                                              "F9861.xml"])
    members = [(f"include/{bv}.h", h), (f"include64/{bv}.h", h), ("specs.zip", inner),
               ("F9860.xml", f9860_row("BSVW", v, desc, sy, st).encode("utf-8")),
               ("F9861.xml", f9861_row(v, st).encode("utf-8")), ("manifest.xml", manifest)]
    par = zip_bytes([Entry(n, b, st.zip_time) for n, b in members])
    return api.BuildResult("view", v, "BSVW", par, warnings=warnings, summary=[
        f"{v}: {len(d['tables'])} tables, {len(d['columns'])} columns, {len(d['joins'])} joins"
        + (", distinct" if d.get("distinct") else "")])
