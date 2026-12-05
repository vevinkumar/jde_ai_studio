"""Table and business-view reads: filter parsing, planning and result shaping on top of a backend.

Filters arrive as text: ALIAS<op>value (op = != < <= > >=), ALIAS IN a|b, ALIAS NOT IN a|b,
ALIAS BETWEEN lo|hi, ALIAS NOT BETWEEN lo|hi, ALIAS LIKE pattern (% and _ wildcards). Filters are ANDed; a bare
"OR" starts a new group. The kernel receives only single-value comparisons: IN, BETWEEN and their negations are
rewritten into them. LIKE, and any filter on a variable-length text column, is applied to fetched rows.
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
from dataclasses import dataclass
from typing import Callable

from .kernel import COMPARISONS, INTEGER_TYPES, Backend, ColRef, Column, Condition

NAME = re.compile(r"[A-Z0-9_]{1,10}")
COLSPEC = re.compile(r"\s*(?:([A-Za-z0-9_]+)(?:#(\d+))?\.)?([A-Za-z0-9_]+)\s*")
MULTI = re.compile(r"(NOT\s+IN|NOT\s+BETWEEN|IN|BETWEEN|LIKE)\s(.*)", re.I | re.S)
SINGLE = re.compile(r"(<=|>=|!=|=|<|>)(.*)", re.S)
MAX_ITEMS = 500


CONNECTOR = re.compile(r"\s+(AND|OR)\s+", re.I)


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        return v[1:-1]
    return value


def _list_values(raw: str) -> list[str]:
    """a|b|c, or SQL style ('a', 'b')."""
    r = raw.strip()
    if r.startswith("(") and r.endswith(")"):
        return [_unquote(v) for v in r[1:-1].split(",")]
    return [_unquote(v) for v in raw.split("|")]


def normalize_where(where: list[str]) -> list[str]:
    """Accept SQL-like filters too: one string may join conditions with AND / OR (outside quotes)."""
    out: list[str] = []
    for w in where:
        if w.strip().upper() == "OR":
            out.append(w)
            continue
        parts = _split_outside_quotes(w)
        for part in parts:
            if part.upper() in ("AND", "OR"):
                if part.upper() == "OR":
                    out.append("OR")
                continue
            out.append(part)
    return out


def _split_outside_quotes(text: str) -> list[str]:
    pieces, buf, quote, i = [], [], None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
            i += 1
            continue
        m = CONNECTOR.match(text, i)
        if m and m.group(1).upper() == "AND" and re.search(r"\bBETWEEN\s+\S+\s*$", "".join(buf), re.I):
            m = None                    # "X BETWEEN lo AND hi" keeps its AND
        if m:
            pieces.append("".join(buf))
            pieces.append(m.group(1).upper())
            buf = []
            i = m.end()
            continue
        buf.append(ch)
        i += 1
    pieces.append("".join(buf))
    if len(pieces) == 1:
        return [text]
    return [p.strip() if p.upper() not in ("AND", "OR") else p for p in pieces]


class QueryError(Exception):
    """The request cannot be run as given."""


@dataclass(frozen=True)
class Filter:
    ref: ColRef
    label: str
    op: str
    values: tuple[str, ...]


def _canonical(ref: ColRef, label: str, raw: str) -> str:
    t = ref.type
    if t == "Date":
        s = raw.strip()
        for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
            try:
                return dt.datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                pass
        raise QueryError(f"{label}: {raw!r} is not a date (use YYYY-MM-DD or MM/DD/YYYY)")
    if t == "Math Numeric":
        try:
            return str(decimal.Decimal(raw.strip()))
        except decimal.InvalidOperation:
            raise QueryError(f"{label}: {raw!r} is not a number") from None
    if t in INTEGER_TYPES:
        try:
            return str(int(raw.strip()))
        except ValueError:
            raise QueryError(f"{label}: {raw!r} is not a whole number") from None
    if t == "Character":
        return raw[:1] if raw else " "
    if t in ("String", "Text"):
        return raw
    raise QueryError(f"{label} is a {t} column and cannot be filtered")


def _like(pattern: str) -> re.Pattern:
    return re.compile("".join(".*" if ch == "%" else "." if ch == "_" else re.escape(ch)
                              for ch in pattern.rstrip()), re.S)


def _row_test(f: Filter) -> Callable[[str], bool]:
    if f.op == "LIKE":
        rx = _like(f.values[0])
        return lambda s: bool(rx.fullmatch(s))
    wanted = {v.rstrip() for v in f.values}
    if f.op in ("=", "IN"):
        return lambda s: s in wanted
    if f.op in ("!=", "NOT IN"):
        return lambda s: s not in wanted
    raise QueryError(f"{f.label} is variable-length text: only =, !=, IN, NOT IN and LIKE work on it")


class Reader:
    def __init__(self, backend: Backend, row_cap: int):
        self.backend = backend
        self.row_cap = row_cap
        self._layouts: dict[tuple[str, str | None], dict[str, Column]] = {}

    # -- layouts ------------------------------------------------------------------------------------------------
    def layout(self, table: str, datasource: str | None) -> dict[str, Column]:
        key = (table, datasource)
        if key not in self._layouts:
            self._layouts[key] = {c.alias: c for c in self.backend.columns(table, datasource)}
        return self._layouts[key]

    def table_columns(self, table: str, datasource: str | None = None) -> dict:
        name = _name(table)
        if name.startswith("V"):
            raise QueryError(f"{name} is a business view: ask for the columns of its tables instead")
        return {"table": name, "datasource": datasource,
                "columns": [c.as_dict() for c in self.layout(name, datasource).values()]}

    # -- reads --------------------------------------------------------------------------------------------------
    def run(self, table: str, where: list[str] | None = None, cols: list[str] | None = None,
            max_rows: int = 0, count: bool = False, datasource: str | None = None) -> dict:
        name = _name(table)
        is_view = name.startswith("V")
        if is_view and not cols and not count:
            raise QueryError(f"{name} is a business view: name the columns as TABLE.ALIAS")

        def resolve(spec: str) -> tuple[ColRef, str]:
            m = COLSPEC.fullmatch(spec)
            if not m:
                raise QueryError(f"bad column {spec!r}")
            tbl, inst, alias = (m.group(1) or "").upper(), int(m.group(2) or 0), m.group(3).upper()
            if not tbl:
                if is_view:
                    raise QueryError(f"{alias}: name business view columns as TABLE.ALIAS")
                tbl = name
            elif not is_view and (tbl != name or inst):
                raise QueryError(f"{spec.strip()} is not a column of {name}")
            col = self.layout(tbl, datasource).get(alias)
            if col is None:
                aliases = ", ".join(list(self.layout(tbl, datasource))[:80])
                raise QueryError(f"{tbl} has no column {alias}. Its column aliases are: {aliases}")
            label = f"{tbl}{'#%d' % inst if inst else ''}.{alias}" if is_view else alias
            return ColRef(tbl, inst, alias, col.type), label

        groups = _split_groups(normalize_where(where or []))
        filters = [[self._parse(w, resolve) for w in g] for g in groups]
        if not is_view:
            self.layout(name, datasource)
        if count:
            out = []
        elif cols:
            out = [resolve(c) for c in cols]
        else:
            out = [] if is_view else [resolve(a) for a in self.layout(name, datasource)]
        limit = min(max_rows, self.row_cap) if max_rows else self.row_cap
        plans = [_expand(g) for g in filters] or [([[]], [])]
        if len(plans) > 1 and any(tests for _, tests in plans):
            runs = plans
        else:
            runs = [([a for alts, _ in plans for a in alts], [t for _, tests in plans for t in tests])]

        dedupe = len(runs) > 1
        key_refs: list[ColRef] = []
        if dedupe:
            key_refs = ([ColRef(name, 0, c.alias, c.type) for c in self.layout(name, datasource).values()]
                        if not is_view else list(dict.fromkeys([r for r, _ in out] +
                                                               [f.ref for g in filters for f in g])))
        seen: set = set()
        rows: list[list[str]] = []
        n, truncated = 0, False
        for alts, tests in runs:
            alts = [] if [] in alts else alts
            test_refs = [r for r, _ in tests]
            refs = [r for r, _ in out] + test_refs + key_refs
            width, tw = len(out), len(test_refs)
            for values in self.backend.select(name, is_view, alts, refs, datasource):
                if tests and not all(t(values[width + i]) for i, (_, t) in enumerate(tests)):
                    continue
                if dedupe:
                    key = values[width + tw:]
                    if key in seen:
                        continue
                    seen.add(key)
                if not count and n >= limit:
                    truncated = True
                    break
                n += 1
                if not count:
                    rows.append(list(values[:width]))
            if truncated:
                break
        result = {"table": name, "datasource": datasource}
        if count:
            result["count"] = n
        else:
            result.update(columns=[label for _, label in out], rows=rows)
        if truncated:
            result["truncated"] = True
            result["limit"] = limit
        return result

    def rows(self, table: str, conditions: list[tuple[str, str, str]], cols: list[str] | None = None,
             max_rows: int = 0, datasource: str | None = None) -> list[dict]:
        """Simple ANDed equality-style reads for metadata lookups; returns dicts without empty values."""
        where = [f"{a}{op}{v}" for a, op, v in conditions]
        layout = self.layout(_name(table), datasource)
        cols = [c for c in (cols or list(layout)) if c in layout]
        res = self.run(table, where, cols, max_rows, False, datasource)
        return [{c: v for c, v in zip(res["columns"], r) if v not in ("", "0")} for r in res["rows"]]

    # -- parsing ------------------------------------------------------------------------------------------------
    def _parse(self, text: str, resolve) -> Filter:
        m = COLSPEC.match(text)
        if not m:
            raise QueryError(f"bad filter {text!r}")
        rest = text[m.end():]
        multi = MULTI.fullmatch(rest)
        if multi:
            ref, label = resolve(text[:m.end()])
            op = " ".join(multi.group(1).upper().split())
            raw = multi.group(2)
            if op == "LIKE":
                if ref.type not in ("String", "Text"):
                    raise QueryError(f"LIKE needs a text column ({label} is {ref.type})")
                return Filter(ref, label, op, (_unquote(raw),))
            parts = _list_values(raw)
            if "BETWEEN" in op and len(parts) == 1 and re.search(r"\s+AND\s+", raw, re.I):
                parts = [_unquote(v) for v in re.split(r"\s+AND\s+", raw.strip(), flags=re.I)]
            if "BETWEEN" in op and len(parts) != 2:
                raise QueryError(f"{op} needs two values lo|hi: {text!r}")
            return Filter(ref, label, op, tuple(_canonical(ref, label, p) for p in parts))
        single = SINGLE.fullmatch(rest)
        if not single:
            raise QueryError(f"bad filter {text!r}: use ALIAS<op>value, or ALIAS IN/NOT IN/BETWEEN/LIKE ...")
        ref, label = resolve(text[:m.end()])
        value = single.group(2)
        if text[:m.end()] != text[:m.end()].rstrip() and value.startswith(" "):
            value = value[1:]          # "ALIAS = value": the space after the operator is layout, not data
        return Filter(ref, label, single.group(1), (_canonical(ref, label, _unquote(value)),))


def _name(table: str) -> str:
    name = (table or "").strip().upper()
    if not NAME.fullmatch(name):
        raise QueryError(f"bad table or view name {table!r}")
    return name


def _split_groups(where: list[str]) -> list[list[str]]:
    groups, cur = [], []
    for w in where:
        if w.strip().upper() == "OR":
            groups.append(cur)
            cur = []
        else:
            cur.append(w)
    groups.append(cur)
    if len(groups) > 1 and not all(groups):
        raise QueryError("OR must sit between two non-empty groups of filters")
    return [g for g in groups if g]


def _expand(group: list[Filter]) -> tuple[list[list[Condition]], list[tuple[ColRef, Callable[[str], bool]]]]:
    """One AND-group as OR-ed lists of single-value conditions, plus tests on fetched rows."""
    alts: list[list[Condition]] = [[]]
    tests = []
    for f in group:
        if f.op == "LIKE" or f.ref.type == "Text":
            tests.append((f.ref, _row_test(f)))
        elif f.op in COMPARISONS:
            alts = [a + [Condition(f.ref, f.op, f.values[0])] for a in alts]
        elif f.op == "IN":
            alts = [a + [Condition(f.ref, "=", v)] for a in alts for v in f.values]
        elif f.op == "NOT IN":
            alts = [a + [Condition(f.ref, "!=", v) for v in f.values] for a in alts]
        elif f.op == "BETWEEN":
            alts = [a + [Condition(f.ref, ">=", f.values[0]), Condition(f.ref, "<=", f.values[1])] for a in alts]
        else:  # NOT BETWEEN
            alts = ([a + [Condition(f.ref, "<", f.values[0])] for a in alts] +
                    [a + [Condition(f.ref, ">", f.values[1])] for a in alts])
        if sum(len(a) for a in alts) > MAX_ITEMS:
            raise QueryError(f"the filters expand to more than {MAX_ITEMS} comparisons; split the query")
    return alts, tests
