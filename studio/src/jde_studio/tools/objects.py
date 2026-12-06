"""Read tools over spec exports: describe an object as it is now, compare it between path codes."""
from __future__ import annotations

from .. import kit
from .base import StudioTool, ToolContext, ToolFailure, obj
from .review import current_export, filter_value, fit, jsonable

OBJECT = {"type": "string", "maxLength": 40, "pattern": r"[A-Za-z0-9_]{1,40}",
          "description": "Object name, e.g. R55DEMO1, P55DEMO1, F55DEMO1, B55DEMO1"}
OTYPE = {"type": "string", "maxLength": 10, "description": "OMW object type (TBLE, BSVW, DSTR, BSFN, UBE, APPL...); "
                                                           "default: the object's own type"}
PATHCODE = {"type": "string", "maxLength": 10, "pattern": r"[A-Za-z0-9_]{1,10}",
            "description": "Path code, e.g. DV920, PY920, PD920 (default: the signed-in environment's)"}


def _meta(export: dict) -> dict:
    return jsonable({k: v for k, v in export.items() if k in ("object", "type", "pathcode", "sha256", "files")})


def view_spec(ctx: ToolContext, args: dict):
    export = current_export(ctx, args["object"], args.get("type"), args.get("pathcode"))
    try:
        described = jsonable(kit.api().describe(export["par"]))
    except kit.KitUnavailable as e:
        raise ToolFailure(str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise ToolFailure(f"cannot describe {args['object']}: {type(e).__name__}: {e}") from None
    if args.get("find"):
        described = filter_value(described, args["find"])
    return fit({"export": _meta(export), "object": described})


def compare(ctx: ToolContext, args: dict):
    name, otype = args["object"], args.get("type")
    before = current_export(ctx, name, otype, args["from_pathcode"])
    after = current_export(ctx, name, otype, args["to_pathcode"])
    out = {"object": name.upper(), "from": _meta(before), "to": _meta(after)}
    if before["par"] == after["par"] or (before.get("sha256") and before.get("sha256") == after.get("sha256")):
        out["identical"] = True
        out["diff"] = ""
        return out
    try:
        text = kit.api().diff(before["par"], after["par"])
    except kit.KitUnavailable as e:
        raise ToolFailure(str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise ToolFailure(f"cannot compare {name}: {type(e).__name__}: {e}") from None
    out["identical"] = not str(text).strip()
    out["diff"] = text if isinstance(text, str) else str(jsonable(text))
    if args.get("find"):
        out["diff"] = filter_value(out["diff"], args["find"])
    return fit(out)


TOOLS = [
    StudioTool("jde_view_spec", "Describe an object as it is checked in now: properties, sections or forms, "
                                "columns, data structures and the event rules as text. Use find to show only the "
                                "lines that mention a word (with a few lines around them).",
               obj(["object"], object=OBJECT, type=OTYPE, pathcode=PATHCODE,
                   find={"type": "string", "maxLength": 100, "description": "Only lines containing this text"}),
               view_spec, requires=("jde_spec_export",)),
    StudioTool("jde_compare", "Compare an object between two path codes (e.g. DV920 and PD920): a readable diff of "
                              "properties, texts and event rules.",
               obj(["object", "from_pathcode", "to_pathcode"], object=OBJECT, from_pathcode=PATHCODE,
                   to_pathcode=PATHCODE, type=OTYPE,
                   find={"type": "string", "maxLength": 100, "description": "Only diff lines containing this text"}),
               compare, requires=("jde_spec_export",)),
]
