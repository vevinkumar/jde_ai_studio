"""Named event rule (NER) generator: one GBRSPEC per function (event rules with BF operands for the data structure
members), BUSFUNC specs and the F9860 / F9861 / F9862 (SIEVSK = the GBRSPEC key) / F9863 rows. An NER PAR has no
source files: BusBuild generates the C source from the event rules.
"""
from __future__ import annotations

import uuid

from .. import api
from .. import er
from .. import lookup
from ..errors import BuildError
from ..par import GBR_HEAD, NS_ATTRS, XML_DECL, Entry, f9860_row, f9861_row, manifest_xml, qa, set_col, \
    stamp_from, zip_bytes
from . import bsfn, common

HELP = """Kind "ner": a named event rule business function (OMW type BSFN, source language NER). The logic is written
in the event rule mini-language; after the restore the developer generates and builds it with BusBuild
(needs_build), unless it is client only.

Definition:
  "name"          N + up to 7 characters, e.g. N55DEMO1
  "description"   max 60 characters
  "parent_dll"    the business function DLL (F9860 SIPARDLL); required
  "client_only"   true = runs on the web server only (no BusBuild); may use Set Grid Cell Icon
  "functions"     [{"name": "GetDemoStatusNER", "description": "...", "ds": "D55DEMO1",
                    "variables": [{"name": "evt_szWork_DL01", "dd": "DL01"}],
                    "er": [ER lines]}]
                  ds: the function's data structure (in the system or new_objects.data_structures);
                  variables: event variables named evt_<name> (datatype and size default to the DD item's);
                  er: event rule lines; BF <member> = a data structure member (member name, or DD alias when
                  unique)
""" + common.COMMON_KEYS + """
ER mini-language (one statement per line):
  // comment (max 80 characters)        If <a> <op> <b> [And|Or <a> <op> <b>]   Else   End If
  While <cond>   End While               ops: = != < > <= >=
  <target> = <operand>                   <target> = <expression>  (+ - * / ^, concat(a, b), rtrim(x), substr(s, 0, 3),
                                          add_days(d, n), round(x, 2), ... in Expression Manager syntax)
  F0006.FetchSingle(1) VA evt_x = MCU, BF szDescription001 <- DL01      Table I/O: index id in (), = key,
  F0006.Select(2) ...   F0006.FetchNext(2) BF x <- DL01   F0006.SelectAll()   <- fetched, -> written
  F55DEMO1.Insert() BF szCostCenter -> MCU, ...   F55DEMO1.Update(1) ... = MCU, ... -> DL01   F55DEMO1.Delete(1) ... = MCU
  GetAuditInfo(D9800100) VA evt_user <- USER     business function: -> in, <- out, <> both; members by name/alias
  system functions of the catalog for batch / business function logic, e.g. Begin Transaction,
  Commit Transaction, Rollback Transaction, Log Message(...)
  operands: VA evt_x, BF <member>, "literal", SV File_IO_Status, CO SUCCESS / CO ERROR, SL DateToday,
            SL UserID, <Blank>, <Null>, <Null Date>
Example:
  {"name": "N55DEMO1", "description": "Demo Status NER", "parent_dll": "CDEMO",
   "functions": [{"name": "GetDemoStatusNER", "description": "Get the status text of a business unit",
                  "ds": "D55DEMO1",
                  "er": ["BF cErrorFlag = \\"0\\"",
                         "F55DEMO1.FetchSingle(1) BF szCostCenter = MCU, BF szDescription001 <- DL01",
                         "If SV File_IO_Status = CO ERROR", "BF cErrorFlag = \\"1\\"", "End If"]}]}
"""


def gbrspec(f: dict, key: str, specs, warnings: list) -> str:
    """GBRSPEC of one NER function: GBREvent, GBRVARs (evt_*), GBROPTIONS, statements."""
    va = {}
    for i, v in enumerate(f.get("variables") or [], start=1):
        name, x, typ = er.variable_xml(i, v, 32, "evt_", f["name"], specs)
        va[name] = (x, typ)
    ds = lookup.ds_layout(specs, f["ds"])
    items = {m["name"]: (m["item_id"], m["type"]) for m in ds.members}
    for alias, ms in ds.by_alias.items():   # BF <alias> when it names one member
        if len(ms) == 1 and alias not in items:
            items[alias] = (ms[0]["item_id"], ms[0]["type"])
    ctx = er.new_context(specs, va=va, bf={"name": f["ds"], "items": items})
    body = "".join(er.compile_lines(common.lines(f.get("er"), f"{f['name']} er"), ctx))
    warnings += [f"{f['name']}: {w}" for w in ctx["warnings"]]
    vars_ = "".join(f"<GBRVAR szVariableName={qa(n)}>{x}</GBRVAR>" for n, (x, _) in va.items())
    head = GBR_HEAD.replace("<GBROPTIONS", vars_ + "<GBROPTIONS", 1)
    return f'{XML_DECL}<GBRSPEC szEventSpecKey="{key}" {NS_ATTRS}>{head}{body}</GBRSPEC>'


@api.register("ner", "named event rule business function: name N55..., description, parent_dll, functions [{name, "
                     "description, ds, variables, er}]", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    defn = dict(defn, functions=[dict(f) for f in defn.get("functions") or []])
    n, desc, dll = bsfn.check_member(defn, "ner")
    defn["name"] = n
    for f in defn["functions"]:
        if not f.get("er"):
            raise BuildError(f"{n}.{f['name']}: no event rules (er)")
    sy = common.system_code(defn)
    st = stamp_from(defn)
    client = bool(defn.get("client_only"))
    keys = {f["name"]: str(uuid.uuid4()) for f in defn["functions"]}
    warnings: list = []
    entries = []
    for f in defn["functions"]:
        entries.append(Entry(f"BUSFUNC/{f['name']}.xml", bsfn.busfunc(defn, f, dll, client).encode("utf-8"),
                             st.zip_time))
        x = gbrspec(f, keys[f["name"]], specs, warnings).encode("utf-8")
        entries.append(Entry(f"GBRSPEC/{keys[f['name']]}.xml", x, st.zip_time))
    inner = zip_bytes(entries)   # NER GBRSPEC entries are written without a zip entry comment
    f9860 = set_col(set_col(f9860_row("BSFN", n, desc, sy, st, (("SIPARDLL", dll),)), "SISRCLNG", "NER"),
                    "SIGTFFU1", "0")
    if client:
        f9860 = set_col(f9860, "SIBFLOCN", "1")
    manifest = manifest_xml("BSFN", n, desc, ["specs.zip", "F9860.xml", "F9861.xml", "F9862.xml", "F9863.xml"],
                            name=f"BSFN_{n}")
    members = [("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")), ("F9861.xml", f9861_row(n, st).encode("utf-8")),
               ("F9862.xml", bsfn.f9862(n, defn["functions"], st, keys).encode("utf-8")),
               ("F9863.xml", bsfn.F9863_EMPTY.encode("utf-8")), ("manifest.xml", manifest)]
    par = zip_bytes([Entry(m, data, st.zip_time) for m, data in members])
    return api.BuildResult("ner", n, "BSFN", par, warnings=warnings, needs_build=not client, summary=[
        f"{n}: {len(defn['functions'])} function(s) in {dll}: "
        + ", ".join(f"{f['name']}({f['ds']}, {len(common.lines(f['er'], 'er'))} ER lines)" for f in defn["functions"]),
        "client-only: runs on the web server, no BusBuild" if client
        else "after the restore: generate and build the NER with BusBuild"])
