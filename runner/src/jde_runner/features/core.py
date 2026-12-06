"""Read tools: probe, tables and views, data dictionary, UDCs, objects, projects, cross reference, scope."""
from __future__ import annotations

from .. import scope as scope_mod
from ..probe import kernel_checks, static_checks, summarize
from . import ToolSpec
from .schemas import COLS, DS, NAME, TABLE, WHERE, obj


def _list(args: dict, key: str) -> list[str]:
    value = args.get(key) or []
    return [str(v) for v in ([value] if isinstance(value, str) else value)]


def _ds(args: dict):
    return (args.get("datasource") or "").strip() or None


def probe(ctx, args):
    return summarize(static_checks(ctx.profile) + kernel_checks(ctx.backend, ctx.profile))


def columns(ctx, args):
    return ctx.reader.table_columns(args["table"], _ds(args))


def count(ctx, args):
    return ctx.reader.run(args["table"], _list(args, "where"), None, 0, True, _ds(args))


def query(ctx, args):
    return ctx.reader.run(args["table"], _list(args, "where"), _list(args, "cols") or None,
                          int(args.get("max_rows") or 0), False, _ds(args))


def dd_item(ctx, args):
    return [ctx.meta.dd_item(i.upper()) for i in _list(args, "items")]


def udc(ctx, args):
    return ctx.meta.udc(args["system_code"].upper(), args["record_type"].upper(), _list(args, "codes") or None)


def find_objects(ctx, args):
    return ctx.meta.find_objects(str(args["text"]), str(args.get("type") or "TBLE"), int(args.get("max_items") or 30))


def object_(ctx, args):
    return [ctx.meta.object(n.upper(), bool(args.get("versions"))) for n in _list(args, "names")]


def project(ctx, args):
    return ctx.meta.project(args["project"].upper())


def where_used(ctx, args):
    kind = args.get("kind", "object")
    name = args["name"] if kind == "function" else args["name"].upper()
    return ctx.meta.where_used(name, kind, bool(args.get("uses")), int(args.get("max_items") or 100))


def scope_show(ctx, args):
    return {"scope": scope_mod.load(ctx.profile.work_dir), "policy": ctx.policy.summary()}


def scope_set(ctx, args):
    """Studio only, after the developer confirmed a scope card. Checked against the policy here."""
    from ..guard import require_build
    require_build(ctx)
    import fnmatch
    projects = [p.strip().upper() for p in args.get("projects", []) if p.strip()]
    for p in projects:
        if not any(fnmatch.fnmatchcase(p, pat) for pat in ctx.policy.project_patterns):
            raise ctx.error(f"project {p} does not match the policy's project patterns")
    names = [n.strip().upper() for n in args.get("names", []) if n.strip()]
    return {"scope": scope_mod.save(ctx.profile.work_dir, {"projects": projects, "names": names,
                                                           "note": str(args.get("note", ""))[:200]})}


TOOLS = [
    ToolSpec("jde_probe", "Check the fat client, the signed-in session and the Tools release.", obj(), probe),
    ToolSpec("jde_table_columns", "Column layout of a table: alias, data type, length, decimals, SQL name.",
             obj(["table"], table=TABLE, datasource=DS), columns),
    ToolSpec("jde_count", "Count the rows of a table or business view that match the filters.",
             obj(["table"], table=TABLE, where=WHERE, datasource=DS), count),
    ToolSpec("jde_query", "Read rows of a table or business view. Name the columns you need; business views need "
                          "columns as TABLE.ALIAS. Returns columns and rows as text; truncated=true when the row "
                          "limit was reached.",
             obj(["table"], table=TABLE, where=WHERE, cols=COLS, max_rows={"type": "integer", "minimum": 1},
                 datasource=DS), query),
    ToolSpec("jde_dd_item", "Data dictionary items: type, size, rules, texts and glossary.",
             obj(["items"], items={"type": "array", "items": NAME, "maxItems": 20}), dd_item),
    ToolSpec("jde_udc", "User defined code type and its values.",
             obj(["system_code", "record_type"], system_code=NAME, record_type=NAME,
                 codes={"type": "array", "items": NAME, "maxItems": 100}), udc),
    ToolSpec("jde_find_objects", "Find objects by words in their name or description, e.g. text 'business unit "
                                 "master' with type TBLE finds the business unit table. Use it whenever you are not "
                                 "sure of a table, view, application or report name.",
             obj(["text"], text={"type": "string", "description": "Words to look for"},
                 type={"type": "string", "enum": ["TBLE", "BSVW", "APPL", "UBE", "BSFN", "DSTR"],
                       "description": "Object type (default TBLE, tables)"},
                 max_items={"type": "integer", "minimum": 1}), find_objects),
    ToolSpec("jde_object", "Object librarian entries (F9860), status per path code (F9861) and optionally versions.",
             obj(["names"], names={"type": "array", "items": NAME, "maxItems": 20}, versions={"type": "boolean"}),
             object_),
    ToolSpec("jde_project", "An OMW project and its objects.", obj(["project"], project=NAME), project),
    ToolSpec("jde_where_used", "Cross reference: where an object, data item or business function is used, or what "
                               "an object uses (uses=true). As current as the last cross reference build.",
             obj(["name"], name=NAME, kind={"type": "string", "enum": ["object", "data_item", "function"]},
                 uses={"type": "boolean"},
                 max_items={"type": "integer", "minimum": 1,
                            "description": "Objects to list (default 100); count is always the full total"}),
             where_used),
    ToolSpec("jde_scope_show", "The confirmed write scope (OMW projects and object names) and the local policy.",
             obj(), scope_show, kernel=False),
    ToolSpec("jde_scope_set", "Studio only: record the scope the developer confirmed.",
             obj(["projects", "names"], projects={"type": "array", "items": NAME, "maxItems": 4},
                 names={"type": "array", "items": NAME, "maxItems": 200}, note={"type": "string"}),
             scope_set, access="write", audience="studio", kernel=False, action="scope"),
]
