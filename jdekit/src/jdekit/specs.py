"""Layouts of existing objects, as generators and the validator need them.

A SpecProvider answers four questions. The Studio implements it by asking the runner for spec exports
(jde_spec_export) and data dictionary items (jde_dd_item); tests use FixtureSpecs.

  table(name) -> {"name": "F0101", "columns": [{"alias", "seq", "type", "length", "decimals"}],
                  "indexes": {1: ["AN8"], ...}, "primary_index": 1}
     seq is the column's 0-based position in the table spec; type is the ER type name (String, Character,
     MathNumeric, Date, Integer, UTime, ...)
  view(name)  -> {"name": "V0101C", "tables": [{"table", "instance"}], "columns": [{"table", "instance", "alias",
                  "type", "length", "decimals"}], "primary_table": "F0101", "primary_keys": ["AN8"]}
  ds(name)    -> {"name": "D0100041", "members": [{"name": "mnAddressNumber", "alias": "AN8", "item_id": 1,
                  "type", "length", "decimals", "required": False}]}        (business function / PO template DS)
  dd(alias)   -> {"alias", "type", "length", "decimals", "c_name", "description", ...}  or None

Optional keys the generators use when present: table "prefix" (column prefix, for C headers) and "indexes"
keys written "ALIAS D" for descending; ds "description", "type" and member "io"; view "joins", "distinct".
Types may be spelled as event rules store them (String, Char, MathNumeric, JDEDate, Int, ID) or as the data
dictionary names them (Character, Math Numeric, Date, Integer, EVDT numbers); a missing column type is taken
from dd(). dd() may also use the runner's keys (data_type, size, c_name).

Unknown names raise SpecError.
"""
from __future__ import annotations

from typing import Protocol


class SpecError(Exception):
    pass


class SpecProvider(Protocol):
    def table(self, name: str) -> dict: ...
    def view(self, name: str) -> dict: ...
    def ds(self, name: str) -> dict: ...
    def dd(self, alias: str) -> dict | None: ...


class FixtureSpecs:
    """In-memory provider: {"tables": {...}, "views": {...}, "ds": {...}, "dd": {...}} in the shapes above."""

    def __init__(self, data: dict):
        self.data = data

    def _get(self, kind: str, name: str) -> dict:
        try:
            return self.data[kind][name.upper()]
        except KeyError:
            raise SpecError(f"no {kind[:-1] if kind.endswith('s') else kind} layout for {name}") from None

    def table(self, name: str) -> dict:
        return self._get("tables", name)

    def view(self, name: str) -> dict:
        return self._get("views", name)

    def ds(self, name: str) -> dict:
        return self._get("ds", name)

    def dd(self, alias: str) -> dict | None:
        return self.data.get("dd", {}).get(alias.upper())
