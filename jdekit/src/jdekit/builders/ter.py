"""Table event rule (TER) generator: one GBRSPEC + GBRLINK (ProductType TER) per trigger event, written into the
table's PAR; the table spec records stay byte-identical. Existing TER events of the base PAR are replaced.

Link file GBRLINK/4.<TABLE>...0.<event id>.xml: <GBRLink ProductType="TER" ApplicationID="<TABLE>" EventID=..
EventSpecKey=../>. A column of the record is <DSOBJTableColumn iSeq="n"> with n = 1-based column position.
"""
from __future__ import annotations

import re
import uuid

from .. import api
from .. import er
from .. import layouts
from .. import lookup
from ..errors import BuildError
from ..events import TABLE_EVENTS
from ..par import GBR_HEAD, NS_ATTRS, XML_DECL, clock, read, spec_entries
from . import common

HELP = """Kind "ter": table event rules (triggers run by the database layer for every insert, update, delete or
fetch through JDE) added to a table. The result is the table's PAR (OMW type TBLE) with the event rules; after the
restore the developer generates and builds them with BusBuild (needs_build).

Definition:
  "source_par_b64"    the table's PAR as base64 (from the repository or a save), or
  "table_definition"  a table definition (kind "table") to build the table and its event rules together
  "events"            {"insert_before": [ER lines], "update_before": [...], ...}: the complete table event
                      rules - existing ones of the base PAR are replaced. Events: """ + ", ".join(TABLE_EVENTS) + """
  "variables"         optional {"<event>": [{"name": "evt_x", "dd": "DL01"}]} event variables
ER lines use the event rule mini-language (see the kind "ner"); TC <alias> = a column of the record being
inserted / updated / deleted / fetched (a BEFORE event may change it before it is written).
""" + common.COMMON_KEYS + """
Example (audit columns stamped on insert and update):
  {"source_par_b64": "<base64 of TBLE_F55DEMO1_60_99.par>",
   "events": {"insert_before": ["GetAuditInfo(D9800100) TC USER <- USER, TC UPMJ <- DTE, TC UPMT <- TME0, TC JOBN <- JOBN"],
              "update_before": ["GetAuditInfo(D9800100) TC USER <- USER, TC UPMJ <- DTE, TC UPMT <- TME0, TC JOBN <- JOBN"]}}
"""


def _base(defn: dict, specs):
    if defn.get("table_definition"):
        from .table import build as build_table
        res = build_table(dict(defn["table_definition"], **{k: defn[k] for k in ("user", "workstation", "project")
                                                             if k in defn}), specs)
        return read(res.par)
    return common.source_par(defn)


@api.register("ter", "table event rules: source_par_b64 (the table's PAR) or table_definition, events "
                     "{insert_before: [ER lines], ...}", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    p = _base(defn, specs)
    if p.type != "TBLE":
        raise BuildError(f"the base PAR is a {p.type or 'unknown'} PAR, not a table (TBLE)")
    table = p.object
    evs = defn.get("events") or {}
    if not isinstance(evs, dict) or not evs:
        raise BuildError("events: {event name: [ER lines]} is required")
    files = dict(p.specs)
    removed = []
    for n in [n for n in files if n.startswith(f"GBRLINK/4.{table}.")]:
        m = re.search(r'EventSpecKey="([^"]+)"', files.pop(n).decode("utf-8", "replace"))
        if m:
            files.pop(f"GBRSPEC/{m.group(1)}.xml", None)
        removed.append(n)
    # the table layout: from the system, else from the base PAR itself
    in_par = layouts.tables(p.specs, p.members).get(table)
    prov = lookup.Overlay(specs, None, {"tables": {table: in_par}}) if in_par else specs
    lay = lookup.table_layout(prov, table)
    ctx_cols = {a: (seq + 1, typ) for a, (seq, typ, _, _) in lay.cols.items()}
    added, warnings, summary = [], [], []
    for ev, lines in evs.items():
        if ev not in TABLE_EVENTS:
            raise BuildError(f"unsupported table event {ev}; supported: {', '.join(TABLE_EVENTS)}")
        va = {}
        for i, v in enumerate((defn.get("variables") or {}).get(ev, []), start=1):
            name, x, typ = er.variable_xml(i, v, 32, "evt_", ev, prov)
            va[name] = (x, typ)
        key, eid = str(uuid.uuid4()), TABLE_EVENTS[ev]
        ctx = er.new_context(prov, sid=table, va=va, tc={"table": table, "cols": ctx_cols})
        body = "".join(er.compile_lines(common.lines(lines, f"events.{ev}"), ctx))
        warnings += [f"{ev}: {w}" for w in ctx["warnings"]]
        vars_ = "".join(f"<GBRVAR szVariableName={er._qa(n)}>{x}</GBRVAR>" for n, (x, _) in va.items())
        head = GBR_HEAD.replace("<GBROPTIONS", vars_ + "<GBROPTIONS", 1)
        files[f"GBRSPEC/{key}.xml"] = (f'{XML_DECL}<GBRSPEC szEventSpecKey="{key}" {NS_ATTRS}>{head}{body}'
                                       "</GBRSPEC>").encode("utf-8")
        link = f"GBRLINK/4.{table}...0.{eid}.xml"
        files[link] = (f'{XML_DECL}<GBRLink ProductType="TER" ApplicationID="{table}" EventID="{eid}" '
                       f'EventSpecKey="{key}" {NS_ATTRS}/>').encode("utf-8")
        added += [f"GBRSPEC/{key}.xml", link]
        summary.append(f"{table} {ev.upper().replace('_', '')} (event {eid}): {len(common.lines(lines, ev))} lines")
    order = [n for n in p.specs if n in files] + added
    when = clock().timetuple()[:6]
    entries = spec_entries(p, files, set(added), order, when)
    par = p.rebuild(entries)
    if removed:
        summary.append(f"replaced {len(removed)} existing table event(s)")
    summary.append("after the restore: generate and build the table event rules with BusBuild")
    return api.BuildResult("ter", table, "TBLE", par, warnings=warnings, needs_build=True, summary=summary)
