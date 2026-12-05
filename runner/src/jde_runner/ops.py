"""Operations a worker runs against the kernel."""
from __future__ import annotations

from .config import Profile
from .kernel import Backend, KernelError
from .meta import Meta
from .probe import kernel_checks, static_checks, summarize
from .query import QueryError, Reader


class OpError(Exception):
    """An operation failed in a way the caller can fix."""


def _list(args: dict, key: str) -> list[str]:
    value = args.get(key) or []
    if isinstance(value, str):
        value = [value]
    return [str(v) for v in value]


def run_op(backend: Backend, profile: Profile, op: str, args: dict):
    reader = Reader(backend, profile.max_rows)
    meta = Meta(reader)
    ds = (args.get("datasource") or "").strip() or None
    try:
        if op == "probe":
            return summarize(static_checks(profile) + kernel_checks(backend, profile))
        if op == "columns":
            return reader.table_columns(args["table"], ds)
        if op == "count":
            return reader.run(args["table"], _list(args, "where"), None, 0, True, ds)
        if op == "query":
            return reader.run(args["table"], _list(args, "where"), _list(args, "cols") or None,
                              int(args.get("max_rows") or 0), False, ds)
        if op == "dd_item":
            items = [i.upper() for i in _list(args, "items")]
            return [meta.dd_item(i) for i in items]
        if op == "udc":
            return meta.udc(args["system_code"].upper(), args["record_type"].upper(), _list(args, "codes") or None)
        if op == "object":
            return [meta.object(n.upper(), bool(args.get("versions"))) for n in _list(args, "names")]
        if op == "project":
            return meta.project(args["project"].upper())
        if op == "find_objects":
            return meta.find_objects(str(args["text"]), str(args.get("type") or "TBLE"),
                                     int(args.get("max_items") or 30))
        if op == "where_used":
            kind = args.get("kind", "object")
            name = args["name"] if kind == "function" else args["name"].upper()
            return meta.where_used(name, kind, bool(args.get("uses")), int(args.get("max_items") or 100))
    except (QueryError, KernelError, ValueError) as e:
        message = str(e)
        if message.startswith("cannot open table") and "data source" not in message:
            message += ". Check the table name: jde_find_objects searches tables by description"
        raise OpError(message) from None
    except KeyError as e:
        raise OpError(f"missing argument {e.args[0]}") from None
    raise OpError(f"unknown operation {op!r}")
