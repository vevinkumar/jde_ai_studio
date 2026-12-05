"""Tool definitions and argument checks. Kernel tools become jobs; the rest answer directly."""
from __future__ import annotations

import re

WAIT = {"type": "number", "minimum": 0, "maximum": 600,
        "description": "Seconds to wait for the result before returning a job id (default from the profile)"}
DS = {"type": "string", "description": "Leave this out. Only set it when the developer names an exact override "
                                       "data source; by default the signed-in environment's own mapping is used"}
WHERE = {"type": "array", "items": {"type": "string"}, "maxItems": 50,
         "description": "Filters, ANDed: 'ALIAS<op>value' (= != < <= > >=), 'ALIAS IN a|b', 'ALIAS NOT IN a|b', "
                        "'ALIAS BETWEEN lo|hi', 'ALIAS NOT BETWEEN lo|hi', 'ALIAS LIKE %text%'. A bare 'OR' "
                        "starts a new group. Business view columns as TABLE.ALIAS. Dates YYYY-MM-DD."}
TABLE = {"type": "string", "description": "Table (e.g. F0101) or business view (e.g. V0101C)"}
COLS = {"type": "array", "items": {"type": "string"}, "maxItems": 200,
        "description": "JDE column aliases such as CO, NAME, CRCD (not English names). Call jde_table_columns first "
                       "if you are not sure of the aliases"}

TOOLS = [
    {"name": "jde_probe", "op": "probe",
     "description": "Check the fat client, the signed-in session and the Tools release.",
     "inputSchema": {"type": "object", "properties": {"wait_seconds": WAIT}}},
    {"name": "jde_table_columns", "op": "columns",
     "description": "Column layout of a table: alias, data type, length, decimals, SQL name.",
     "inputSchema": {"type": "object", "required": ["table"],
                     "properties": {"table": TABLE, "datasource": DS, "wait_seconds": WAIT}}},
    {"name": "jde_count", "op": "count",
     "description": "Count the rows of a table or business view that match the filters.",
     "inputSchema": {"type": "object", "required": ["table"],
                     "properties": {"table": TABLE, "where": WHERE, "datasource": DS, "wait_seconds": WAIT}}},
    {"name": "jde_query", "op": "query",
     "description": "Read rows of a table or business view. Name the columns you need; business views need "
                    "columns as TABLE.ALIAS. Returns columns and rows as text; truncated=true when the row "
                    "limit was reached.",
     "inputSchema": {"type": "object", "required": ["table"],
                     "properties": {"table": TABLE, "where": WHERE,
                                    "cols": COLS,
                                    "max_rows": {"type": "integer", "minimum": 1},
                                    "datasource": DS, "wait_seconds": WAIT}}},
    {"name": "jde_dd_item", "op": "dd_item",
     "description": "Data dictionary items: type, size, rules, texts and glossary.",
     "inputSchema": {"type": "object", "required": ["items"],
                     "properties": {"items": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                                    "wait_seconds": WAIT}}},
    {"name": "jde_udc", "op": "udc",
     "description": "User defined code type and its values.",
     "inputSchema": {"type": "object", "required": ["system_code", "record_type"],
                     "properties": {"system_code": {"type": "string"}, "record_type": {"type": "string"},
                                    "codes": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
                                    "wait_seconds": WAIT}}},
    {"name": "jde_find_objects", "op": "find_objects",
     "description": "Find objects by words in their name or description, e.g. text 'business unit master' with "
                    "type TBLE finds the business unit table. Use it whenever you are not sure of a table, view, "
                    "application or report name.",
     "inputSchema": {"type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string", "description": "Words to look for"},
                                    "type": {"type": "string", "enum": ["TBLE", "BSVW", "APPL", "UBE", "BSFN", "DSTR"],
                                             "description": "Object type (default TBLE, tables)"},
                                    "max_items": {"type": "integer", "minimum": 1},
                                    "wait_seconds": WAIT}}},
    {"name": "jde_object", "op": "object",
     "description": "Object librarian entries (F9860), status per path code (F9861) and optionally versions.",
     "inputSchema": {"type": "object", "required": ["names"],
                     "properties": {"names": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                                    "versions": {"type": "boolean"}, "wait_seconds": WAIT}}},
    {"name": "jde_project", "op": "project",
     "description": "An OMW project and its objects.",
     "inputSchema": {"type": "object", "required": ["project"],
                     "properties": {"project": {"type": "string"}, "wait_seconds": WAIT}}},
    {"name": "jde_where_used", "op": "where_used",
     "description": "Cross reference: where an object, data item or business function is used, or what an "
                    "object uses (uses=true). As current as the last cross reference build.",
     "inputSchema": {"type": "object", "required": ["name"],
                     "properties": {"name": {"type": "string"},
                                    "kind": {"type": "string", "enum": ["object", "data_item", "function"]},
                                    "uses": {"type": "boolean"},
                                    "max_items": {"type": "integer", "minimum": 1,
                                                  "description": "Objects to list (default 100); count is always the full total"},
                                    "wait_seconds": WAIT}}},
    {"name": "jde_job_status", "op": None,
     "description": "Status or result of a job returned by another tool.",
     "inputSchema": {"type": "object", "required": ["job_id"],
                     "properties": {"job_id": {"type": "string"}, "wait_seconds": WAIT}}},
    {"name": "jde_settings", "op": None,
     "description": "The active instance profile and local policy.",
     "inputSchema": {"type": "object", "properties": {}}},
]
BY_NAME = {t["name"]: t for t in TOOLS}
TOKEN = re.compile(r"[A-Za-z0-9_ ]{1,40}")


class ArgError(Exception):
    pass


READ_ONLY = {"readOnlyHint": True, "destructiveHint": False}


def public_list() -> list[dict]:
    """Tool definitions as MCP lists them. Every phase 1 tool only reads."""
    return [dict({k: v for k, v in t.items() if k != "op"}, annotations=READ_ONLY) for t in TOOLS]


def check_args(tool: dict, args: dict) -> dict:
    """Type checks against the schema, plus name tokens; returns the arguments without wait_seconds."""
    if not isinstance(args, dict):
        raise ArgError("arguments must be an object")
    schema = tool["inputSchema"]
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if args.get(key) in (None, "", []):
            raise ArgError(f"{key} is required")
    out = {}
    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            raise ArgError(f"unknown argument {key}")
        if key == "wait_seconds":
            continue
        kind = spec["type"]
        if kind == "string":
            if not isinstance(value, str) or len(value) > 200:
                raise ArgError(f"{key} must be a string of at most 200 characters")
            if "enum" in spec and value not in spec["enum"]:
                raise ArgError(f"{key} must be one of {', '.join(spec['enum'])}")
        elif kind == "array":
            if not isinstance(value, list) or not all(isinstance(v, str) and len(v) <= 500 for v in value):
                raise ArgError(f"{key} must be a list of strings")
            if len(value) > spec.get("maxItems", 100):
                raise ArgError(f"{key} has more than {spec.get('maxItems', 100)} items")
        elif kind == "integer":
            if not isinstance(value, int) or isinstance(value, bool) or value < spec.get("minimum", 0):
                raise ArgError(f"{key} must be an integer of at least {spec.get('minimum', 0)}")
        elif kind == "boolean":
            if not isinstance(value, bool):
                raise ArgError(f"{key} must be true or false")
        out[key] = value
    for key in ("system_code", "record_type", "project"):
        if key in out and not TOKEN.fullmatch(out[key]):
            raise ArgError(f"{key} has characters that are not allowed")
    for key in ("items", "names"):
        for v in out.get(key, []):
            if not TOKEN.fullmatch(v):
                raise ArgError(f"{key}: {v!r} has characters that are not allowed")
    if "name" in out and not re.fullmatch(r"[A-Za-z0-9_]{1,40}", out["name"]):
        raise ArgError("name has characters that are not allowed")
    return out
