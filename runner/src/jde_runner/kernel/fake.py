"""In-memory backend loaded from a JSON fixture, for tests and offline demos.

Fixture: {"release": "9.2.26.0", "environment": "DEMO", "datasources": ["Business Data - TEST"],
          "tables": {"F0010": {"columns": [{"alias": "CO", "type": "String", "length": 5}], "rows": [{...}]}},
          "views": {"V0006A": {"rows": [{"F0006.MCU": "...", "F0010.NAME": "..."}]}},
          "glossary": {"CO": "text"}}
Dates in rows are YYYY-MM-DD. View rows are keyed TABLE.ALIAS (TABLE#n.ALIAS for instance n).
"""
from __future__ import annotations

import decimal
import json
from pathlib import Path
from typing import Iterator, Sequence

from .base import INTEGER_TYPES, ColRef, Column, Condition, KernelError

_CHECK = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
          "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


class FakeBackend:
    def __init__(self, fixture: Path):
        try:
            self._db = json.loads(Path(fixture).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise KernelError(f"cannot load fixture {fixture}: {e}") from None
        self.release = self._db.get("release")

    system_bin = None
    henv = huser = None

    def fn(self, name, restype=None, argtypes=None, required=True):
        if required:
            raise KernelError(f"kernel function {name} is not available in the offline fake backend")
        return None

    def session_info(self) -> dict:
        return {"environment": self._db.get("environment"), "release": self.release}

    def close(self) -> None:
        pass

    def _check_ds(self, datasource: str | None) -> None:
        if datasource and datasource not in self._db.get("datasources", []):
            raise KernelError(f"unknown data source {datasource!r}")

    def _table(self, name: str) -> dict:
        t = self._db.get("tables", {}).get(name)
        if t is None:
            raise KernelError(f"cannot open table {name} (unknown, or no access)")
        return t

    def columns(self, table: str, datasource: str | None) -> list[Column]:
        self._check_ds(datasource)
        return [Column(alias=c["alias"], type=c["type"], length=c.get("length", 0), decimals=c.get("decimals", 0),
                       sql_name=c.get("sql_name", "")) for c in self._table(table)["columns"]]

    def select(self, name: str, is_view: bool, groups: Sequence[Sequence[Condition]],
               refs: Sequence[ColRef], datasource: str | None) -> Iterator[tuple[str, ...]]:
        self._check_ds(datasource)
        if is_view:
            view = self._db.get("views", {}).get(name)
            if view is None:
                raise KernelError(f"cannot open business view {name} (unknown, or no access)")
            rows, key = view["rows"], _view_key
        else:
            rows, key = self._table(name)["rows"], (lambda r: r.alias)
        for row in rows:
            if groups and not any(all(_match(row.get(key(c.ref)), c) for c in g) for g in groups):
                continue
            yield tuple(_text(row.get(key(r)), r.type) for r in refs)

    def glossary(self, item: str) -> str | None:
        return self._db.get("glossary", {}).get(item)


def _view_key(ref: ColRef) -> str:
    return f"{ref.table}{'#%d' % ref.instance if ref.instance else ''}.{ref.alias}"


def _typed(value, t: str):
    if t == "Math Numeric" or t in INTEGER_TYPES:
        return decimal.Decimal(str(value if value not in (None, "") else 0))
    return "" if value is None else str(value)


def _match(value, cond: Condition) -> bool:
    return _CHECK[cond.op](_typed(value, cond.ref.type), _typed(cond.value, cond.ref.type))


def _text(value, t: str) -> str:
    if value is None:
        return ""
    if t == "Math Numeric" or t in INTEGER_TYPES:
        return str(decimal.Decimal(str(value)))
    return str(value).rstrip()
