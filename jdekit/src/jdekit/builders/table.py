"""Table (TBLE) generator.

specs.zip holds one XML row per Table Design record: DDTABL (F98710 header), DDCLMN (F98711 columns, TDPSEQ =
1-based position, TDSQLC = prefix + alias), DDKEYH (F98712 index headers), DDKEYD (F98713 index columns). The PAR
also carries the generated C header in include/ and include64/ (identical except the index id macros, "1L" vs
"1"). Importing the PAR creates the table spec; the database table is generated afterwards (Generate Table).
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from .. import api
from .. import datatypes as T
from ..errors import BuildError
from ..par import ROW_DECL, Entry, f9860_row, f9861_row, manifest_xml, stamp_from, zip_bytes
from . import common

TYPES = (T.STRING, T.CHAR, T.MATH, T.DATE)
MERGE_COLS = ("JDEVERS", "MRGMOD", "MRGOPT", "FFU1", "FFU2")

HELP = """Kind "table": a new table (OMW type TBLE). The PAR holds the table spec and its C header; after the
restore the developer generates the database table (Generate Table) - the build does not create it.

Definition:
  "name"          F + up to 9 characters, e.g. F55DEMO1
  "description"   max 60 characters
  "prefix"        2-character column prefix (SQL column = prefix + alias), e.g. "DM"
  "columns"       [{"dd": "MCU"}, {"dd": "DL01"}, {"dd": "AMT", "type": "MathNumeric"}, ...] in table order;
                  each DD alias must exist; type (String, Char, MathNumeric, Date) and size (String length) come
                  from the data dictionary unless given
  "indexes"       [{"name": "PrimaryKey", "primary": true, "unique": true, "keys": ["MCU", "UPMJ D"]}, ...]
                  index 1 = the first entry and must be the only primary index; "ALIAS D" = descending;
                  index names are letters and digits (they become C macros)
""" + common.COMMON_KEYS + """
Example:
  {"name": "F55DEMO1", "description": "Demo Status Table", "prefix": "DM",
   "columns": [{"dd": "MCU"}, {"dd": "DL01"}, {"dd": "AMT"}, {"dd": "USER"}, {"dd": "PID"}, {"dd": "JOBN"},
               {"dd": "UPMJ"}, {"dd": "UPMT"}],
   "indexes": [{"name": "PrimaryKey", "primary": true, "unique": true, "keys": ["MCU"]}]}
Table event rules are added with the kind "ter".
"""


def resolve(defn: dict, specs) -> dict:
    """Checked copy of the definition with type and size on every column."""
    d = dict(defn)
    t = d["name"] = str(defn.get("name", "")).upper()
    if not re.fullmatch(r"F[0-9A-Z]{1,9}", t):
        raise BuildError("table name must look like F55DEMO1 (F + up to 9 characters)")
    pfx = str(defn.get("prefix", "")).upper()
    if not re.fullmatch(r"[A-Z][0-9A-Z]", pfx):
        raise BuildError("prefix: 2 characters, e.g. DM (SQL column name = prefix + DD alias)")
    d["prefix"] = pfx
    common.text(defn, "description", t, 60)
    cols = []
    for c in defn.get("columns") or []:
        if not isinstance(c, dict) or not c.get("dd"):
            raise BuildError(f"{t}: every column needs dd (data dictionary alias)")
        c = dict(c, dd=str(c["dd"]).upper())
        if c.get("type"):
            c["type"] = common.check_type(c["type"], TYPES, f"{t}.{c['dd']}")
        if not c.get("type") or (c["type"] == T.STRING and not isinstance(c.get("size"), int)):
            dd = common.dd_item(specs, c["dd"], f"{t} column {c['dd']}")
            if not c.get("type"):
                if dd["type"] not in TYPES:
                    raise BuildError(f"{t}.{c['dd']}: data dictionary type {dd['type']} is not supported in tables "
                                     f"(supported: {', '.join(TYPES)})")
                c["type"] = dd["type"]
            if c["type"] == T.STRING and not isinstance(c.get("size"), int):
                c["size"] = dd["length"]
            c.setdefault("decimals", dd["decimals"])
        if c["type"] == T.STRING and not isinstance(c.get("size"), int):
            raise BuildError(f"{t}.{c['dd']}: String needs size (DD length)")
        cols.append(c)
    if not cols:
        raise BuildError(f"{t}: columns are required")
    dds = [c["dd"] for c in cols]
    if len(set(dds)) != len(dds):
        raise BuildError(f"{t}: duplicate column")
    d["columns"] = cols
    ixs = defn.get("indexes") or []
    if not ixs or [bool(ix.get("primary")) for ix in ixs].count(True) != 1 or not ixs[0].get("primary"):
        raise BuildError(f"{t}: index 1 (the first entry) must be the only primary index")
    for ix in ixs:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", str(ix.get("name", ""))):
            raise BuildError(f"{t}: index name {ix.get('name')!r}: letters and digits only (it becomes a C macro)")
        if not ix.get("keys"):
            raise BuildError(f"{t}: index {ix['name']} has no keys")
        for k in ix["keys"]:
            dd, *desc = str(k).upper().split()
            if dd not in dds or desc not in ([], ["D"], ["A"]):
                raise BuildError(f"{t}: index {ix['name']}: bad key {k!r} (a column alias, optionally + ' D')")
    d["indexes"] = [dict(ix, keys=[" ".join(str(k).upper().split()) for k in ix["keys"]]) for ix in ixs]
    return d


def _row(table: str, prefix: str, values: list) -> str:
    cols = values + [(c, "") for c in MERGE_COLS]
    body = "".join(f'<col name="{prefix}{k}">{escape(str(v))}</col>' for k, v in cols)
    return f'{ROW_DECL}<table name="{table}"><row>{body}</row></table>'


def _c_field(col: dict, pfx: str) -> tuple[str, int]:
    """(declaration, byte size) as the header generator writes it."""
    t, name = col["type"], f"{pfx.lower()}{T.c_name(col['dd']).lower()}"
    if t == T.STRING:
        return f"{name}[{col['size'] + 1}];", 2 * (col["size"] + 1)
    if t == T.CHAR:
        return f"{name};", 2
    return f"{name};", 50 if t == T.MATH else 6


def _c_struct(cols: list, pfx: str, out: list, nid: bool) -> None:
    off = 0
    for col in cols:
        decl, size = _c_field(col, pfx)
        if nid:
            out.append(f'#define NID_{T.c_name(col["dd"])} _J("{col["dd"]}")')
        out.append(f"  {T.C_TYPES[col['type']]:<15}{decl:<26}/* {off} to {off + size - 1} */")
        off += size


def header(d: dict, today, long_ids: bool) -> bytes:
    """include/<table>.h (long_ids: index ids "1L") or include64/<table>.h ("1"), CRLF."""
    t, pfx, cols = d["name"], d["prefix"], d["columns"]
    by_dd = {c["dd"]: c for c in cols}
    out = ["/**", f" * Table Definition - {t}", " *", " * Copyright Oracle USA", " *",
           " * This is a JDEdwards EnterpriseOne generated file.", " * Do not modify this file.",
           " * Only re-generate with the appropriate tool.",
           f" * Generation Date : {today.month}/{today.day}/{today.year}",
           " */", "", f"#ifndef __{t}__", f"#define __{t}__", "", f"#define DATA_VERSION_{t} 1",
           f'#define NID_{t} _J("{t}")', f'#define STABLENAME_{t} _J("{t}")', "", "typedef struct", "{"]
    _c_struct(cols, pfx, out, True)
    out += [f"}} {t} , *LP{t};", "", "/* PRIMARY INDEX */"]
    for n, ix in enumerate(d["indexes"], 1):
        if n > 1:
            out.append("")
        out += [f"/* {ix['name']} */", f"#define ID_{t}_{ix['name'].upper()} {n}{'L' if long_ids else ''}",
                "typedef struct", "{"]
        _c_struct([by_dd[k.split()[0]] for k in ix["keys"]], pfx, out, False)
        out.append(f"}} KEY{n}_{t} , *LPKEY{n}_{t};")
    out += ["", f"#endif /* __{t}__ */", ""]
    return "\r\n".join(out).encode("utf-8")


def spec_files(d: dict) -> dict[str, str]:
    t = d["name"]
    files = {f"DDTABL/{t}.xml": _row("F98710", "TH", [("OBNM", t)])}
    for seq, c in enumerate(d["columns"], 1):
        files[f"DDCLMN/{t}.{c['dd']}.xml"] = _row("F98711", "TD", [
            ("OBNM", t), ("OBND", c["dd"]), ("SQLC", d["prefix"] + c["dd"]), ("PSEQ", seq)])
    for n, ix in enumerate(d["indexes"], 1):
        files[f"DDKEYH/{t}.{n}.xml"] = _row("F98712", "TP", [
            ("OBNM", t), ("INID", n), ("DESC", ix["name"]), ("PRMF", int(bool(ix.get("primary")))),
            ("UNIQ", int(bool(ix.get("unique") or ix.get("primary"))))])
        for pos, k in enumerate(ix["keys"], 1):
            dd, *desc = k.split()
            files[f"DDKEYD/{t}.{n}.{dd}.xml"] = _row("F98713", "TL", [
                ("OBNM", t), ("INID", n), ("OBND", dd), ("CMPI", pos), ("SRTO", "D" if desc == ["D"] else "A")])
    return files


ORDER = {"DDCLMN": 0, "DDKEYD": 1, "DDKEYH": 2, "DDTABL": 3}    # OMW export order


def layout_of(defn: dict, specs) -> dict:
    """SpecProvider table shape of a table definition."""
    d = resolve(defn, specs)
    return {"name": d["name"], "prefix": d["prefix"], "primary_index": 1,
            "columns": [{"alias": c["dd"], "seq": n, "type": c["type"], "length": c.get("size"),
                         "decimals": c.get("decimals", 0)} for n, c in enumerate(d["columns"])],
            "indexes": {n: list(ix["keys"]) for n, ix in enumerate(d["indexes"], 1)}}


@api.register("table", "new table: name F55..., description, prefix, columns [{dd}], indexes [{name, primary, "
                       "unique, keys}]", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    from .. import lookup
    specs = lookup.with_new_objects(specs, defn)
    d = resolve(defn, specs)
    t, desc, sy = d["name"], d["description"], common.system_code(defn)
    st = stamp_from(defn)
    files = spec_files(d)
    inner = zip_bytes([Entry(n, files[n].encode("utf-8"), st.zip_time)
                       for n in sorted(files, key=lambda n: (ORDER[n.split("/")[0]], n))])
    f9860 = f9860_row("TBLE", t, desc, sy, st, (("SIPFX", d["prefix"]),))
    manifest = manifest_xml("TBLE", t, desc, [f"include\\{t}.h", f"include64\\{t}.h", "specs.zip", "F9860.xml",
                                              "F9861.xml"])
    members = [(f"include/{t}.h", header(d, st.now.date(), True)), (f"include64/{t}.h", header(d, st.now.date(), False)),
               ("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")),
               ("F9861.xml", f9861_row(t, st).encode("utf-8")), ("manifest.xml", manifest)]
    par = zip_bytes([Entry(n, b, st.zip_time) for n, b in members])
    return api.BuildResult("table", t, "TBLE", par, summary=[
        f"{t}: {len(d['columns'])} columns, {len(d['indexes'])} indexes, {len(files)} spec files",
        "after the restore: generate the database table (Table Design Aid / OMW Generate Table)"])
