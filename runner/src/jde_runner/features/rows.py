"""Test rows in custom tables (F55-F59), written through JDB in the signed-in session like any application
writes them, so table event rules run too. The row layout comes from the table's header in the path code.
"""
from __future__ import annotations

from .. import guard
from ..context import OpError
from ..kernel.omw import omw_session
from . import ToolSpec
from .omw import with_session
from .schemas import TABLE, obj

OPS = ("insert", "update", "delete")
MAX_RETURNED = 50


def key_values(key_cols: list[str], key) -> list:
    """Key values in index order from {ALIAS: value} (the leading key columns, any order) or a list of values
    in index order. Numeric keys are given as displayed (1 or 1.000)."""
    cols = [c.upper() for c in key_cols]
    if isinstance(key, list):
        if len(key) > len(cols):
            raise OpError(f"the index has {len(cols)} key columns ({', '.join(cols)})")
        return list(key)
    if not isinstance(key, dict):
        raise OpError("key: {ALIAS: value} for the leading key columns of the index")
    got = {str(k).strip().upper(): v for k, v in key.items()}
    if len(got) != len(key):
        raise OpError("key: a column is given twice")
    unknown = sorted(set(got) - set(cols))
    if unknown:
        raise OpError(f"key: {', '.join(unknown)} is not a key column of the index ({', '.join(cols)})")
    lead = cols[:len(got)]
    if set(lead) != set(got):
        raise OpError(f"key: give the leading key columns of the index ({', '.join(cols)})")
    return [got[c] for c in lead]


def column_values(columns: list, values) -> dict:
    """{member: value} from {ALIAS: value}; every alias must be a column of the table."""
    if not isinstance(values, dict):
        raise OpError("values: {ALIAS: value}")
    members = {m.upper(): m for m, _, _ in columns}
    out = {}
    for k, v in values.items():
        m = members.get(str(k).strip().upper())
        if m is None:
            raise OpError(f"values: {k} is not a column; columns: {', '.join(members)}")
        out[m] = v
    return out


def _clean(row: dict) -> dict:
    return {k.upper(): (v.rstrip() if isinstance(v, str) else v) for k, v in row.items()}


@with_session
def rows_write(ctx, args):
    env = guard.require_write_env(ctx)
    table = guard.require_custom_table(ctx, args.get("table", ""))
    op = str(args.get("op") or "").strip().lower()
    if op not in OPS:
        raise OpError(f"op must be one of {', '.join(OPS)}")
    index = int(args.get("index") or 1)
    s = omw_session(ctx)
    t = s.tables
    columns = t.columns(table)
    key_cols = t.key_columns(table, index)
    result = {"table": table, "op": op, "index": index, "environment": env}
    if op == "insert":
        values = column_values(columns, args.get("values") or {})
        if not values:
            raise OpError("values are required for an insert")
        missing = [c.upper() for c in key_cols if c not in values]
        if missing:
            raise OpError(f"values: the key columns {', '.join(missing)} are required")
        kv = [values[c] for c in key_cols]
        if t.select(table, kv, index, 1):
            raise OpError(f"{table} already has a row with key {kv}")
        t.insert(table, values)
        result["rows"] = [_clean(r) for r in t.select(table, kv, index, 1)]
        return result
    if not args.get("key"):
        raise OpError(f"{op} needs key")
    kv = key_values(key_cols, args["key"])
    if not kv:
        raise OpError(f"{op} needs at least the first key column ({key_cols[0].upper()})")
    before = t.select(table, kv, index)
    if not before:
        raise OpError(f"no {table} row with key {kv}")
    if op == "update":
        values = column_values(columns, args.get("values") or {})
        if not values:
            raise OpError("values are required for an update")
        if len(kv) != len(key_cols):
            raise OpError(f"an update needs the full key ({', '.join(c.upper() for c in key_cols)})")
        changed_keys = [c.upper() for c in key_cols if c in values]
        if changed_keys:
            raise OpError(f"key columns ({', '.join(changed_keys)}) cannot be updated; delete and insert instead")
        t.update(table, index, kv, values)
        result["rows"] = [_clean(r) for r in t.select(table, kv, index, MAX_RETURNED)]
        return result
    t.delete(table, index, kv)
    result["deleted"] = [_clean(r) for r in before[:MAX_RETURNED]]
    result["count"] = len(before)
    return result


TOOLS = [
    ToolSpec("jde_rows_write", "Insert, update or delete test rows in a custom table (F55-F59) in the signed-in "
                               "write environment. Columns are aliases (MCU, DL01); key gives the leading index key "
                               "columns as {ALIAS: value} (stored formats apply, e.g. MCU right-justified in 12). "
                               "Table event rules run as in the client. A partial key deletes every matching row.",
             obj(["table", "op"], table=TABLE, op={"type": "string", "enum": list(OPS)},
                 values={"type": "object", "description": "{ALIAS: value}; dates YYYY-MM-DD"},
                 key={"type": "object", "description": "{ALIAS: value} for the leading key columns of the index"},
                 index={"type": "integer", "minimum": 1, "description": "Index id (default 1, the primary key)"}),
             rows_write, access="write", action="rows"),
]
