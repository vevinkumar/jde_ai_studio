"""Read tools for development: business function signatures, spec exports and checked-in PARs from central objects,
versions with processing options and data selection, and the client's runtime logs."""
from __future__ import annotations

import base64
import hashlib
import os
import re

from ..kernel import specs_export as sx
from ..kernel import ube as ubek
from ..kernel.bsfn import BsfnError, find_ds_body, header_files, parse_members, ds_body
from ..kernel.dev_tables import port
from . import ToolSpec
from .schemas import obj

OBJECT_NAME = re.compile(r"[A-Z0-9_]{1,10}")
FUNCTION_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")
MAX_BINARY = 25 << 20
MAX_DETAIL_VERSIONS = 20
EVDT_KIND = {1: "Character", 2: "String", 9: "Math Numeric", 11: "Date", 15: "Integer", 3: "Short", 5: "Integer",
             7: "Integer"}

OBJECT = {"type": "string", "maxLength": 10, "description": "Object name, e.g. R55DEMO1, P55DEMO1, F55DEMO1, B55DEMO1"}
PATHCODE = {"type": "string", "maxLength": 10,
            "description": "Path code whose central objects are read (default: the signed-in environment's)"}
FUNCTION = {"type": "string", "maxLength": 64, "description": "Business function name, case-sensitive"}
OBJECT_TYPE = {"type": "string", "enum": list(sx.TYPES), "description": "Object type (default: from F9860)"}


# -- shared helpers (also used by the run feature) -----------------------------------------------------------------
def object_name(ctx, value, what: str = "object") -> str:
    name = str(value or "").strip().upper()
    if not OBJECT_NAME.fullmatch(name):
        raise ctx.error(f"bad {what} name {value!r}")
    return name


def function_name(ctx, value) -> str:
    name = str(value or "").strip()
    if not FUNCTION_NAME.fullmatch(name):
        raise ctx.error(f"bad function name {value!r}")
    return name


def environment(ctx) -> str:
    return (ctx.backend.session_info().get("environment") or "").strip()


def session_pathcode(ctx) -> str:
    env = environment(ctx)
    pathcode = port(ctx.backend, "session").pathcode(env) if env else ""
    if not pathcode:
        raise ctx.error(f"the path code of environment {env or 'unknown'} is not known; name the path code")
    return pathcode.upper()


def require_datasource(ctx, ds: str) -> str:
    if not ctx.policy.datasource_allowed(ds):
        raise ctx.error(f"data source {ds!r} is not allowed by the local policy (allowed_datasources)")
    return ds


def central(ctx, pathcode: str | None = None) -> tuple[str, str]:
    """(path code, central objects data source); the session's path code by default."""
    pc = (pathcode or "").strip().upper() or session_pathcode(ctx)
    pattern = str(ctx.profile.section("dev").get("central_datasource") or "Central Objects - {pathcode}")
    try:
        ds = sx.central_datasource(pc, pattern)
    except sx.ExportError as e:
        raise ctx.error(str(e)) from None
    return pc, require_datasource(ctx, ds)


def release(ctx) -> str:
    return str(ctx.profile.section("omw").get("release") or "E920").strip()


def client_root(ctx) -> str:
    """The client's install folder: the parent of system\\bin64."""
    sb = ctx.profile.system_bin or ""
    return os.path.dirname(os.path.dirname(sb.rstrip("\\/"))) if sb else ""


def print_queue(ctx) -> str:
    q = str(ctx.profile.section("ube").get("print_queue") or "").strip()
    root = client_root(ctx)
    return q or (os.path.join(root, "PrintQueue") if root else "")


def columns(ctx, table: str, wanted: list[str], datasource: str | None = None) -> list[str]:
    layout = ctx.reader.layout(table, datasource)
    return [c for c in wanted if c in layout]


def dd_info(ctx, aliases) -> dict:
    """{alias: {"type", "length", "decimals"}} from F9210 for the given aliases."""
    aliases = sorted({a for a in aliases if a and re.fullmatch(r"[A-Z0-9_$#@]{1,10}", a)})
    if not aliases:
        return {}
    cols = columns(ctx, "F9210", ["DTAI", "OWTP", "DTAS", "DTAD"])
    out = {}
    for k in range(0, len(aliases), 200):
        res = ctx.reader.run("F9210", [f"DTAI IN {'|'.join(aliases[k:k + 200])}"], cols, 0, False, None)
        for row in res["rows"]:
            r = dict(zip(res["columns"], row))
            t = r.get("OWTP", "")
            out[r["DTAI"]] = {"type": EVDT_KIND.get(int(t), "Other") if t.isdigit() else None,
                              "length": int(r["DTAS"]) if r.get("DTAS", "").isdigit() else None,
                              "decimals": int(r["DTAD"]) if r.get("DTAD", "").isdigit() else 0}
    return out


def binary(data: bytes) -> dict:
    if len(data) > MAX_BINARY:
        raise ValueError(f"the file is {len(data)} bytes; the limit is {MAX_BINARY} bytes")
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


# -- business function layout --------------------------------------------------------------------------------------
def find_header(ctx, member: str, dsname: str, pathcode: str):
    """(label, struct body) of tagDS<dsname>: the client's headers first, then the checked-in PAR."""
    root = client_root(ctx)
    extra = [str(d) for d in (ctx.profile.section("dev").get("include_dirs") or []) if str(d).strip()]
    dirs = extra + ([os.path.join(root, pathcode, "include"), os.path.join(root, pathcode, "include64")]
                    if root else [])
    sysinc = os.path.join(root, "system", "include") if root else None
    f, body = find_ds_body(header_files(member, dirs, sysinc), dsname)
    if f is not None:
        return f, body
    pattern = str(ctx.profile.section("dev").get("central_datasource") or "Central Objects - {pathcode}")
    ds = sx.central_datasource(pathcode, pattern)
    if not ctx.policy.datasource_allowed(ds):
        return None, None
    try:
        par, meta = sx.central_par(port(ctx.backend, "tables"), member, ds, release(ctx))
    except sx.KernelError:
        return None, None
    if par is None:
        return None, None
    src = sx.source_entries(par)
    for name in sorted(src, key=lambda n: (not n.startswith("include64/"), n)):
        if name.lower().endswith(".h"):
            body = ds_body(src[name].decode("latin-1"), dsname)
            if body is not None:
                return f"{ds} F98780R {member} {name}", body
    return None, None


def bsfn_layout(ctx, function: str) -> dict:
    """F9862 entry, DSTMPL members and the C members of the data structure. 'members' is None when the header
    was not found (the function cannot be called then)."""
    cols = columns(ctx, "F9862", ["OBNM", "FCTNM", "MD", "DSTNM"])
    found = ctx.reader.rows("F9862", [("FCTNM", "=", function)], cols=cols, max_rows=1)
    if not found:
        raise ctx.error(f"business function {function!r} not found in F9862 (names are case-sensitive)")
    f = found[0]
    member, dsname = f.get("OBNM", ""), f.get("DSTNM", "")
    out = {"function": function, "object": member, "description": f.get("MD", ""), "ds_template": dsname,
           "header": None, "members": [] if not dsname else None, "template": []}
    if not dsname:
        return out
    tmpl = port(ctx.backend, "bsfn").ds_template(dsname) or []
    out["template"] = tmpl
    header, body = find_header(ctx, member, dsname, session_pathcode(ctx))
    if body is not None:
        try:
            members = parse_members(body, header)
        except BsfnError as e:
            raise ctx.error(str(e)) from None
        spec = {m["name"]: m for m in tmpl}
        for m in members:
            t = spec.get(m["name"], {})
            m.update(alias=t.get("alias", ""), required=t.get("required", False), io=t.get("io", ""))
        out.update(header=header, members=members)
    return out


def parameters(ctx, layout: dict) -> list[dict]:
    members = layout["members"]
    rows = members if members is not None else [dict(m, kind=None) for m in layout["template"]]
    dd = dd_info(ctx, [m.get("alias", "") for m in rows])
    out = []
    for m in rows:
        d = dd.get(m.get("alias", ""), {})
        kind = m.get("kind") or d.get("type") or ubek.po_kind(m["name"])
        length = d.get("length")
        if length is None:
            length = (m["chars"] - 1) if m.get("chars") else (1 if kind == "Character" else 0)
        p = {"name": m["name"], "alias": m.get("alias", ""), "type": kind, "length": length,
             "decimals": d.get("decimals", 0) if kind == "Math Numeric" else 0,
             "required": bool(m.get("required")), "io": m.get("io", "")}
        if m.get("c_type"):
            p["c_type"] = m["c_type"]
        out.append(p)
    return out


def bsfn_info(ctx, args):
    layout = bsfn_layout(ctx, function_name(ctx, args["function"]))
    res = {k: layout[k] for k in ("function", "object", "description", "ds_template")}
    res["parameters"] = parameters(ctx, layout)
    res["header"] = layout["header"]
    res["callable"] = layout["members"] is not None
    if layout["members"] is None:
        res["note"] = (f"struct tagDS{layout['ds_template']} was not found in the client's headers nor in the "
                       "checked-in PAR; parameters come from the data structure spec, and the function cannot be "
                       "called until its header is on this client")
    return res


# -- spec export and checked-in PAR ----------------------------------------------------------------------------------
def object_type(ctx, name: str, given: str | None) -> str:
    if given:
        t = given.strip().upper()
        if t not in sx.TYPES:
            raise ctx.error(f"type must be one of {', '.join(sx.TYPES)}")
        return t
    rows = ctx.reader.rows("F9860", [("OBNM", "=", name)], cols=["FUNO"], max_rows=1)
    t = sx.export_type(rows[0].get("FUNO", "") if rows else "")
    if not t:
        raise ctx.error(f"{name} is not in the object librarian (F9860); give its type")
    if t not in sx.TYPES:
        raise ctx.error(f"{name} is a {t}; supported types: {', '.join(sx.TYPES)}")
    return t


def spec_export(ctx, args):
    name = object_name(ctx, args["object"])
    pathcode, ds = central(ctx, args.get("pathcode"))
    otype = object_type(ctx, name, args.get("type"))
    tables = port(ctx.backend, "tables")
    ner_keys = set()
    if otype == "BSFN":
        cols = columns(ctx, "F9862", ["EVSK"])
        if cols:
            ner_keys = {r["EVSK"] for r in ctx.reader.rows("F9862", [("OBNM", "=", name)], cols=cols)
                        if r.get("EVSK")}
    versions = bool(args.get("versions"))
    files, warnings = sx.export(tables, name, ds, otype, versions, ner_keys)
    counts: dict[str, int] = {}
    for n in files:
        counts[n.split("/")[0]] = counts.get(n.split("/")[0], 0) + 1
    info = {"object": name, "type": otype, "pathcode": pathcode, "datasource": ds, "versions": versions,
            "files": counts, "warnings": warnings}
    extra = {}
    if otype == "BSFN":
        extra, info["source"] = sx.bsfn_source(tables, name, ds, release(ctx))
    par = sx.write_par(files, info, extra)
    res = {"object": name, "type": otype, "pathcode": pathcode, "datasource": ds, **binary(par),
           "par_b64": b64(par), "files": sorted(files) + sorted(extra), "counts": counts}
    if warnings:
        res["warnings"] = warnings
    if "source" in info:
        res["source"] = info["source"]
    return res


def central_get(ctx, args):
    name = object_name(ctx, args["object"])
    pathcode, ds = central(ctx, args.get("pathcode"))
    rls = release(ctx)
    par, meta = sx.central_par(port(ctx.backend, "tables"), name, ds, rls)
    if par is None:
        raise ctx.error(f"{name}/{rls}: no checked-in PAR (F98780R) in {ds!r}; never checked in to this path code, "
                        "or another release")
    res = {"object": name, "pathcode": pathcode, "datasource": ds, "release": rls, **binary(par),
           "par_b64": b64(par), "files": sx.inner_names(par), "source": sorted(sx.source_entries(par)),
           "repository_user": meta["user"], "repository_updated": meta["updated"]}
    if args.get("type"):
        res["type"] = str(args["type"]).upper()
    return res


# -- versions ------------------------------------------------------------------------------------------------------
VERSION_COLS = ["VERS", "JD", "USER", "VCD", "VED", "EXCL", "CHKOUTSTS", "CHKOUTDAT", "MKEY", "VRSAVAIL", "DSTNM"]
VERSION_LABELS = {"VERS": "version", "JD": "title", "USER": "user", "VCD": "created", "VED": "changed",
                  "EXCL": "security", "CHKOUTSTS": "checkout_status", "CHKOUTDAT": "checkout_date",
                  "MKEY": "machine", "VRSAVAIL": "availability", "DSTNM": "po_template"}


def processing_options(ctx, name: str, version: str) -> dict:
    found = port(ctx.backend, "ube").version_po(name, version)
    if found is None:
        return {"note": "version not found in F983051"}
    template, text = found
    if not template:
        return {"template": None, "values": []}
    members = port(ctx.backend, "bsfn").ds_template(template)
    if members is None:
        return {"template": template, "note": f"PO template {template} not found"}
    dd = dd_info(ctx, [m["alias"] for m in members])
    for m in members:
        m["type"] = (dd.get(m["alias"], {}).get("type") or ubek.po_kind(m["name"]))
    return {"template": template, "values": ubek.po_values(members, ubek.decode_podata(text, members))}


def selections(tables, ds: str, name: str, version: str, template_cache: dict) -> list[dict]:
    """Effective data selection per section: the version's override record, else the template's."""
    def records(vers):
        out = {}
        for r in tables.rows("F98761", ds, {"OBNM": name, "VERS": vers, "RCRDTP": "7"}):
            out[ubek.section_of(r)] = r
        return out

    if "+" not in template_cache:
        template_cache["+"] = records("+")
    own = records(version)
    out = []
    for sid in sorted(set(template_cache["+"]) | set(own), key=lambda s: (len(s), s)):
        rec, source = (own[sid], "version") if sid in own else (template_cache["+"][sid], "template")
        lines = ubek.selection_text(sx.inflate(rec.get("RDABLOB") or b""))
        if lines is None:
            out.append({"section": sid, "source": source, "note": "selection record could not be read"})
        elif lines or source == "version":
            out.append({"section": sid, "source": source, "criteria": lines})
    return out


def versions(ctx, args):
    name = object_name(ctx, args["object"])
    wanted = [object_name(ctx, v, "version") for v in (args.get("versions") or [])]
    cols = columns(ctx, "F983051", VERSION_COLS)
    rows = ctx.reader.rows("F983051", [("PID", "=", name)], cols=cols)
    if wanted:
        rows = [r for r in rows if r.get("VERS") in wanted]
    items = [{VERSION_LABELS[k]: v for k, v in r.items() if k in VERSION_LABELS} for r in rows]
    res = {"object": name, "count": len(items), "versions": items}
    want_po, want_ds = bool(args.get("po")), bool(args.get("data_selection"))
    if not (want_po or want_ds):
        return res
    detail = items[:MAX_DETAIL_VERSIONS]
    notes = []
    if len(items) > len(detail):
        notes.append(f"details for the first {len(detail)} versions only; name the versions you need")
    tables = ds = None
    if want_ds:
        if not name.startswith("R"):
            notes.append("data selection applies to batch versions (reports) only")
            want_ds = False
        else:
            pathcode, ds = central(ctx, args.get("pathcode"))
            tables = port(ctx.backend, "tables")
            res["data_selection_source"] = ds
            notes.append("data selection is read from the checked-in specs; a version that exists only on this "
                         "client shows the template's selection")
    cache: dict = {}
    for v in detail:
        if want_po:
            v["processing_options"] = processing_options(ctx, name, v["version"])
        if want_ds:
            v["data_selection"] = selections(tables, ds, name, v["version"], cache)
    if notes:
        res["notes"] = notes
    return res


# -- logs -----------------------------------------------------------------------------------------------------------
def log_settings(ctx) -> dict:
    from ..kernel import logs
    ini = str(ctx.profile.section("dev").get("jde_ini") or "").strip() or logs.default_ini()
    return logs.settings(ini, client_root(ctx), print_queue(ctx))


def logs_tool(ctx, args):
    from ..kernel import logs
    st = log_settings(ctx)
    action = args.get("action") or "settings"
    try:
        since = logs.since_time(args.get("since"))
        if action == "settings":
            return st
        if action == "files":
            return {"log_dir": st["log_dir"], "ube_log_dir": st["ube_log_dir"],
                    "files": logs.list_files(st, since, bool(args.get("all")), int(args.get("max_items") or 40))}
        if args.get("file"):
            files = [logs.resolve_file(st, str(args["file"]))]
        else:
            files = logs.default_files(st, bool(args.get("debug")))
            if not files:
                raise ctx.error(f"no log files in {st['log_dir'] or 'the log folder (unknown)'}")
        grep = None
        if args.get("grep"):
            try:
                grep = re.compile(str(args["grep"]), re.I)
            except re.error as e:
                raise ctx.error(f"grep is not a valid regular expression: {e}") from None
        return logs.show(st, files, since, grep, bool(args.get("errors")), int(args.get("max_entries") or 200))
    except logs.LogError as e:
        raise ctx.error(str(e)) from None


TOOLS = [
    ToolSpec("jde_bsfn_info", "Business function signature: F9862 entry, data structure and its members (data item "
                              "alias, type, length, decimals, required, in/out) from the C header and the data "
                              "structure spec. Use before jde_bsfn_call.",
             obj(["function"], function=FUNCTION), bsfn_info),
    ToolSpec("jde_spec_export", "Studio only: an object's specs from a path code's central objects, as a PAR-shaped "
                                "zip (specs.zip with the spec XML; BSFN/NER also with the checked-in .c/.h). For "
                                "reading and comparing, not for import.",
             obj(["object"], object=OBJECT, type=OBJECT_TYPE, pathcode=PATHCODE,
                 versions={"type": "boolean", "description": "UBE: also the version-level spec records"}),
             spec_export, audience="studio"),
    ToolSpec("jde_central_get", "Studio only: the checked-in PAR of an object from the OMW repository (F98780R) of "
                                "a path code's central objects, as the last check-in wrote it (BSFN/NER with the "
                                ".c/.h source). Read-only: no check-out, no token.",
             obj(["object"], object=OBJECT, type=OBJECT_TYPE, pathcode=PATHCODE), central_get, audience="studio"),
    ToolSpec("jde_versions", "Versions of a report or application (F983051), optionally with their processing "
                             "option values (po=true) and, for reports, the data selection per section from the "
                             "checked-in specs (data_selection=true).",
             obj(["object"], object=OBJECT,
                 versions={"type": "array", "items": {"type": "string", "maxLength": 10}, "maxItems": 50,
                           "description": "Only these versions (default: all)"},
                 po={"type": "boolean", "description": "Include processing option values"},
                 data_selection={"type": "boolean", "description": "Include the data selection (reports)"},
                 pathcode=PATHCODE), versions),
    ToolSpec("jde_logs", "The fat client's runtime logs, read-only: action settings (logging settings from "
                         "jde.ini and the log folders), files (log files, newest first), show (entries of jde.log, "
                         "or of one file such as a UBE log, sorted by time; filter with grep, since, errors).",
             obj(["action"], action={"type": "string", "enum": ["settings", "files", "show"]},
                 file={"type": "string", "maxLength": 120, "description": "show: a file name from the files action"},
                 grep={"type": "string", "maxLength": 200, "description": "show: regular expression (case-insensitive)"},
                 since={"type": "string", "maxLength": 40, "description": "30m, 2h, 1d or an ISO time"},
                 errors={"type": "boolean", "description": "show: only entries that look like errors"},
                 debug={"type": "boolean", "description": "show: also the jdedebug logs"},
                 all={"type": "boolean", "description": "files: also empty files"},
                 max_entries={"type": "integer", "minimum": 1, "description": "show: last N entries (default 200)"},
                 max_items={"type": "integer", "minimum": 1, "description": "files: newest N files (default 40)"}),
             logs_tool, kernel=False),
]
