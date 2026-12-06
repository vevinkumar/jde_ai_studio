"""RunnerSpecProvider: layouts of existing objects for jdekit, read through the conversation's runner.

Tables, business views and data structures come from the runner's spec export (jde_spec_export, PAR layout),
turned into jdekit's shapes by jdekit.api.layouts_from_export. Data dictionary items come from jde_dd_item.
Everything is cached for the life of the provider (one per conversation).
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from .. import kit
from .base import ToolContext, ToolFailure, decode_checked

try:
    from jdekit.specs import SpecError
except ImportError:                      # jdekit missing: the build tools say so when they are called
    class SpecError(Exception):          # type: ignore[no-redef]
        pass

MAX_EXPORTS = 64
TYPE_KEYS = {"TBLE": "tables", "BSVW": "views", "DSTR": "ds"}


def _int(value, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def dd_shape(item: dict) -> dict | None:
    """A jde_dd_item answer in jdekit's dd shape (the original fields are kept as well)."""
    if not isinstance(item, dict) or not item.get("found", True) or not item.get("alias"):
        return None
    texts = item.get("texts") or []
    description = ""
    for t in texts:
        if isinstance(t, dict) and str(t.get("DSCR", "")).strip():
            description = str(t["DSCR"]).strip()
            if not str(t.get("LNGP", "")).strip():
                break
    out = dict(item)
    out.update({"alias": str(item["alias"]).strip(),
                "type": str(item.get("data_type", "")).replace(" ", ""),
                "length": _int(item.get("size")),
                "decimals": _int(item.get("decimals")),
                "c_name": str(item.get("c_name", "")).strip(),
                "description": description})
    return out


class RunnerSpecProvider:
    """jdekit SpecProvider over the runner. `context` is a ToolContext (only its runner() is used)."""

    def __init__(self, context: ToolContext | None = None):
        self.context = context
        self._exports: OrderedDict = OrderedDict()      # (object, type, pathcode) -> export
        self._layouts: dict = {}                        # (object, type) -> layouts dict
        self._dd: dict = {}
        self._lock = threading.RLock()

    def bind(self, context: ToolContext) -> "RunnerSpecProvider":
        self.context = context
        return self

    # -- raw exports -------------------------------------------------------------------------------------------
    def export(self, obj: str, otype: str | None = None, pathcode: str | None = None) -> dict:
        """{"par": bytes, "object", "type", "pathcode", "sha256", "files"} of the object's current specs."""
        key = (obj.strip().upper(), (otype or "").upper(), (pathcode or "").upper())
        with self._lock:
            if key in self._exports:
                self._exports.move_to_end(key)
                return self._exports[key]
        args = {"object": key[0]}
        if key[1]:
            args["type"] = key[1]
        if key[2]:
            args["pathcode"] = key[2]
        try:
            answer = self.context.runner("jde_spec_export", args)
            if not isinstance(answer, dict):
                raise ToolFailure("jde_spec_export returned no export")
            par = decode_checked(answer.get("par_b64"), answer.get("sha256"), f"spec export of {key[0]}")
        except ToolFailure as e:
            raise SpecError(str(e)) from None
        entry = {k: v for k, v in answer.items() if k != "par_b64"}
        entry["par"] = par
        with self._lock:
            self._exports[key] = entry
            while len(self._exports) > MAX_EXPORTS:
                self._exports.popitem(last=False)
        return entry

    def _layout(self, otype: str, name: str) -> dict:
        n = name.strip().upper()
        with self._lock:
            layouts = self._layouts.get((n, otype))
        if layouts is None:
            par = self.export(n, otype)["par"]
            try:
                layouts = kit.api().layouts_from_export(par, dd=self._dd_or_none)
            except kit.KitUnavailable as e:
                raise SpecError(str(e)) from None
            with self._lock:
                self._layouts[(n, otype)] = layouts
        found = (layouts or {}).get(TYPE_KEYS[otype], {})
        for key, value in found.items():
            if str(key).upper() == n:
                return value
        raise SpecError(f"the spec export of {n} has no {TYPE_KEYS[otype].rstrip('s')} layout")

    # -- SpecProvider ------------------------------------------------------------------------------------------
    def table(self, name: str) -> dict:
        return self._layout("TBLE", name)

    def view(self, name: str) -> dict:
        return self._layout("BSVW", name)

    def ds(self, name: str) -> dict:
        return self._layout("DSTR", name)

    def _dd_or_none(self, alias: str) -> dict | None:
        """Column types for layouts_from_export: the data dictionary item, or None when it cannot be read."""
        try:
            return self.dd(alias)
        except SpecError:
            return None

    def dd(self, alias: str) -> dict | None:
        a = alias.strip().upper()
        with self._lock:
            if a in self._dd:
                return self._dd[a]
        try:
            answer = self.context.runner("jde_dd_item", {"items": [a]})
        except ToolFailure as e:
            raise SpecError(str(e)) from None
        item = dd_shape(answer[0]) if isinstance(answer, list) and answer else None
        with self._lock:
            self._dd[a] = item
        return item
