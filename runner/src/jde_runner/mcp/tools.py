"""Tool listing and argument checks, from the feature registry."""
from __future__ import annotations

import re

from ..features import ToolSpec, registry

TOKEN = re.compile(r"[A-Za-z0-9_ ]{1,40}")


class ArgError(Exception):
    pass


def spec(name: str) -> ToolSpec | None:
    return registry().get(name)


SERVER_TOOLS = [
    {"name": "jde_job_status", "description": "Status or result of a job returned by another tool.",
     "inputSchema": {"type": "object", "required": ["job_id"],
                     "properties": {"job_id": {"type": "string"},
                                    "wait_seconds": {"type": "number", "minimum": 0, "maximum": 600}}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "audience": "model"}},
    {"name": "jde_settings", "description": "The active instance profile and local policy.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "audience": "model"}},
]


def public_list(policy=None, include_studio: bool = False) -> list[dict]:
    """MCP tool definitions. Write tools are listed only in build mode; Studio-only tools only on the link; tools on
    an extended feature only when the policy switches that feature on."""
    out = []
    for s in registry().values():
        if s.access == "write" and (policy is None or policy.mode != "build"):
            continue
        if s.audience == "studio" and not include_studio:
            continue
        if s.feature and (policy is None or not policy.allows_feature(s.feature)):
            continue
        out.append({"name": s.name, "description": s.description, "inputSchema": s.schema,
                    "annotations": {"readOnlyHint": s.access == "read", "destructiveHint": False,
                                    "audience": s.audience}})
    return out + SERVER_TOOLS


def _check(key: str, value, sp: dict, path: str) -> None:
    kind = sp.get("type")
    where = f"{path}{key}"
    if kind == "string":
        if not isinstance(value, str) or len(value) > sp.get("maxLength", 200):
            raise ArgError(f"{where} must be a string of at most {sp.get('maxLength', 200)} characters")
        if "enum" in sp and value not in sp["enum"]:
            raise ArgError(f"{where} must be one of {', '.join(sp['enum'])}")
    elif kind == "array":
        if not isinstance(value, list) or len(value) > sp.get("maxItems", 100):
            raise ArgError(f"{where} must be a list of at most {sp.get('maxItems', 100)} items")
        for i, v in enumerate(value):
            _check(f"[{i}]", v, sp.get("items", {}), where)
    elif kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool) or value < sp.get("minimum", 0):
            raise ArgError(f"{where} must be an integer of at least {sp.get('minimum', 0)}")
    elif kind == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ArgError(f"{where} must be a number")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ArgError(f"{where} must be true or false")
    elif kind == "object":
        if not isinstance(value, dict):
            raise ArgError(f"{where} must be an object")


def check_args(tool: ToolSpec, args: dict) -> dict:
    """Type checks against the schema, plus name tokens; returns the arguments without wait_seconds."""
    if not isinstance(args, dict):
        raise ArgError("arguments must be an object")
    props = tool.schema.get("properties", {})
    for key in tool.schema.get("required", []):
        if args.get(key) in (None, "", []):
            raise ArgError(f"{key} is required")
    out = {}
    for key, value in args.items():
        sp = props.get(key)
        if sp is None:
            raise ArgError(f"unknown argument {key}")
        if key == "wait_seconds":
            continue
        _check(key, value, sp, "")
        out[key] = value
    for key in ("system_code", "record_type", "project"):
        if isinstance(out.get(key), str) and not TOKEN.fullmatch(out[key]):
            raise ArgError(f"{key} has characters that are not allowed")
    for key in ("items", "names", "projects"):
        for v in out.get(key, []) if isinstance(out.get(key), list) else []:
            if isinstance(v, str) and not re.fullmatch(r"[A-Za-z0-9_ *?|]{1,40}", v):
                raise ArgError(f"{key}: {v!r} has characters that are not allowed")
    if isinstance(out.get("name"), str) and tool.name == "jde_where_used" and \
            not re.fullmatch(r"[A-Za-z0-9_]{1,40}", out["name"]):
        raise ArgError("name has characters that are not allowed")
    return out
