"""Normalized layouts from a SpecProvider, as the event rule compiler, generators and validator use them.

The provider shapes (specs.py) are mapped onto small records with event rule type names; missing column types
are filled from the data dictionary (specs.dd). Results are cached per provider object.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import datatypes as T
from .errors import BuildError
from .specs import SpecError


@dataclass
class TableLayout:
    name: str
    cols: dict           # alias -> (0-based seq, ER type or None, length, decimals)
    indexes: dict        # index id -> [key aliases]
    primary: int = 1
    prefix: str = ""
    descending: dict = field(default_factory=dict)   # index id -> {alias} sorted descending


@dataclass
class DsLayout:
    name: str
    members: list        # [{"name", "alias", "item_id", "type", "length", "required", "io"}] in item order
    by_name: dict = field(default_factory=dict)
    by_alias: dict = field(default_factory=dict)

    def resolve(self, ref: str) -> dict:
        """A member by its name (szCompany) or, when unique, by its DD alias (CO)."""
        if ref in self.by_name:
            return self.by_name[ref]
        hits = self.by_alias.get(ref, [])
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise KeyError(f"{self.name}: alias {ref} names several members "
                           f"({', '.join(m['name'] for m in hits)}); use the member name")
        raise KeyError(f"{self.name} has no member {ref} (members: "
                       + ", ".join(f"{m['name']}/{m['alias']}" for m in self.members) + ")")


def _cache(specs) -> dict:
    c = getattr(specs, "_jdekit_cache", None)
    if c is None:
        c = {}
        try:
            specs._jdekit_cache = c
        except AttributeError:
            pass
    return c


def dd_info(specs, alias: str) -> dict | None:
    """Data dictionary item normalized: {"alias", "type", "length", "decimals", "c_name", "description"};
    accepts the provider keys type/data_type/evdt, length/size, decimals, c_name/member, description/name."""
    cache = _cache(specs)
    key = ("dd", alias.upper())
    if key in cache:
        return cache[key]
    try:
        raw = specs.dd(alias.upper())
    except SpecError:
        raw = None
    out = None
    if raw and raw.get("found", True):
        typ = T.er_type(raw.get("type") or raw.get("data_type") or raw.get("evdt"))
        length = _int(raw.get("length", raw.get("size")))
        c_name = str(raw.get("c_name") or raw.get("member") or "").strip()
        desc = str(raw.get("description") or raw.get("name") or raw.get("alpha_description") or "").strip()
        if not desc and isinstance(raw.get("texts"), list) and raw["texts"]:
            t0 = raw["texts"][0]
            desc = str(t0.get("DSCR") or t0.get("description") or "").strip() if isinstance(t0, dict) else ""
        out = {"alias": alias.upper(), "type": typ, "length": length, "decimals": _int(raw.get("decimals")) or 0,
               "c_name": c_name, "description": desc or c_name}
    cache[key] = out
    return out


def _int(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(str(v).strip())
    except ValueError:
        return None


def table_layout(specs, name: str, need_types: bool = True) -> TableLayout:
    cache = _cache(specs)
    key = ("table", name.upper(), need_types)
    if key in cache:
        return cache[key]
    try:
        raw = specs.table(name.upper())
    except SpecError as e:
        raise BuildError(f"table {name}: no layout ({e}); export the table's specs first") from None
    cols = {}
    for n, c in enumerate(raw.get("columns", [])):
        alias = str(c["alias"]).upper()
        typ = T.er_type(c.get("type"))
        length, dec = _int(c.get("length")), _int(c.get("decimals")) or 0
        if typ is None or (typ == T.STRING and not length):
            d = dd_info(specs, alias)
            if d:
                typ = typ or d["type"]
                length = length or d["length"]
                dec = dec or d["decimals"]
        if need_types and typ is None:
            raise BuildError(f"table {name}: type of column {alias} unknown (no type in the layout and no data "
                             "dictionary item)")
        seq = _int(c.get("seq"))
        cols[alias] = (n if seq is None else seq, typ, length, dec)
    idx = {}
    desc_keys = {}
    for k, keys in (raw.get("indexes") or {}).items():
        ks = []
        for item in keys:
            a = item["alias"] if isinstance(item, dict) else str(item)
            parts = a.split()
            ks.append(parts[0].upper())
            if len(parts) > 1 and parts[1].upper().startswith("D") or (isinstance(item, dict) and str(
                    item.get("order", "A")).upper().startswith("D")):
                desc_keys.setdefault(int(k), set()).add(parts[0].upper())
        idx[int(k)] = ks
    out = TableLayout(name.upper(), cols, idx, _int(raw.get("primary_index")) or 1, str(raw.get("prefix") or ""),
                      desc_keys)
    cache[key] = out
    return out


def view_columns(specs, view: str) -> dict:
    """{(table, alias): (ER type, length)} of a business view; types come from the view layout, the tables or
    the data dictionary."""
    cache = _cache(specs)
    key = ("view", view.upper())
    if key in cache:
        return cache[key]
    try:
        raw = specs.view(view.upper())
    except SpecError as e:
        raise BuildError(f"business view {view}: no layout ({e}); export the view's specs first") from None
    out = {}
    for c in raw.get("columns", []):
        t, a = str(c["table"]).upper(), str(c["alias"]).upper()
        typ, length = T.er_type(c.get("type")), _int(c.get("length"))
        if typ is None or (typ == T.STRING and not length):
            try:
                tc = table_layout(specs, t, need_types=False).cols.get(a)
            except BuildError:
                tc = None
            if tc and tc[1]:
                typ, length = typ or tc[1], length or tc[2]
        if typ is None or (typ == T.STRING and not length):
            d = dd_info(specs, a)
            if d:
                typ, length = typ or d["type"], length or d["length"]
        out[(t, a)] = (typ, length)
    cache[key] = out
    return out


def view_raw(specs, view: str) -> dict:
    try:
        return specs.view(view.upper())
    except SpecError as e:
        raise BuildError(f"business view {view}: no layout ({e}); export the view's specs first") from None


def ds_layout(specs, name: str) -> DsLayout:
    cache = _cache(specs)
    key = ("ds", name.upper())
    if key in cache:
        return cache[key]
    try:
        raw = specs.ds(name.upper())
    except SpecError as e:
        raise BuildError(f"data structure {name}: no layout ({e}); export its specs first") from None
    members = []
    for n, m in enumerate(raw.get("members", []), start=1):
        mname = str(m.get("name") or m.get("field") or "")
        typ = T.er_type(m.get("type")) or T.type_from_field(mname)
        alias = str(m.get("alias") or "").upper()
        length = _int(m.get("length"))
        if (typ is None or (typ == T.STRING and not length)) and alias:
            d = dd_info(specs, alias)
            if d:
                typ, length = typ or d["type"], length or d["length"]
        members.append({"name": mname, "alias": alias, "item_id": _int(m.get("item_id")) or n,
                        "type": typ or T.STRING, "length": length, "required": bool(m.get("required")),
                        "io": str(m.get("io") or "BOTH").upper()})
    members.sort(key=lambda m: m["item_id"])
    out = DsLayout(name.upper(), members)
    for m in members:
        if m["name"]:
            out.by_name[m["name"]] = m
        if m["alias"]:
            out.by_alias.setdefault(m["alias"], []).append(m)
    cache[key] = out
    return out


# --- objects defined in the same change ---------------------------------------------------------------------------
class Overlay:
    """A SpecProvider that answers from definitions of objects built in the same change (not in the system yet)
    before it asks the base provider. new_objects = {"tables": [table definitions], "views": [view definitions],
    "data_structures": [dstr definitions]} in the formats of the table / view / dstr kinds."""

    def __init__(self, base, new_objects: dict | None, shapes: dict | None = None):
        self.base = base
        self.shapes = {k: {n.upper(): v for n, v in (shapes or {}).get(k, {}).items()} for k in ("tables", "views", "ds")}
        self.defs = {"tables": {}, "views": {}, "ds": {}}
        for kind, key in (("tables", "tables"), ("views", "views"), ("data_structures", "ds")):
            for d in (new_objects or {}).get(kind, []):
                if not isinstance(d, dict) or not d.get("name"):
                    raise BuildError(f"new_objects.{kind}: every entry needs a name")
                self.defs[key][str(d["name"]).upper()] = d
        self._done: dict = {}

    def _shape(self, kind: str, name: str):
        key = (kind, name.upper())
        if key not in self._done:
            from .builders import dstr, table, view   # the generators know their definition formats
            d = self.defs[kind][name.upper()]
            fn = {"tables": table.layout_of, "views": view.layout_of, "ds": dstr.layout_of}[kind]
            self._done[key] = fn(d, self)
        return self._done[key]

    def table(self, name: str) -> dict:
        if name.upper() in self.shapes["tables"]:
            return self.shapes["tables"][name.upper()]
        return self._shape("tables", name) if name.upper() in self.defs["tables"] else self.base.table(name)

    def view(self, name: str) -> dict:
        if name.upper() in self.shapes["views"]:
            return self.shapes["views"][name.upper()]
        return self._shape("views", name) if name.upper() in self.defs["views"] else self.base.view(name)

    def ds(self, name: str) -> dict:
        if name.upper() in self.shapes["ds"]:
            return self.shapes["ds"][name.upper()]
        return self._shape("ds", name) if name.upper() in self.defs["ds"] else self.base.ds(name)

    def dd(self, alias: str) -> dict | None:
        return self.base.dd(alias)


def with_new_objects(specs, defn: dict):
    """The provider for a build: the base provider, overlaid with defn["new_objects"] when given."""
    if defn.get("new_objects"):
        return Overlay(specs, defn["new_objects"])
    return specs


NAME_RE = {
    "table": r"F[0-9A-Z]{1,9}", "view": r"V[0-9A-Z]{1,9}", "ube": r"R[0-9A-Z]{1,9}", "appl": r"P[0-9A-Z]{1,9}",
    "po": r"T[0-9A-Z]{1,9}", "ds": r"D[0-9A-Z]{1,9}", "gt": r"GT[0-9A-Z]{1,8}", "bsfn": r"B[0-9A-Z]{1,7}",
    "ner": r"N[0-9A-Z]{1,7}"}


def check_name(kind: str, name: object, example: str) -> str:
    n = str(name or "").upper()
    if not re.fullmatch(NAME_RE[kind], n):
        raise BuildError(f"name {name!r} must look like {example}")
    return n
