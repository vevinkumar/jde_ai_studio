"""Helpers shared by the generators: definition checks, data dictionary lookups, PAR assembly."""
from __future__ import annotations

import base64
import binascii
import hashlib
import re

from .. import datatypes as T
from .. import lookup
from ..errors import BuildError, ParError
from ..par import Par, read

# keys every definition may carry (written into F9860 / F9861)
COMMON_KEYS = """
Common keys of every definition:
  "system_code"   system code (default "55")
  "project"       OMW project the object goes to (F9861 comment); "user", "workstation" (F9860 / F9861 audit)
  "new_objects"   {"tables": [...], "views": [...], "data_structures": [...]}: definitions (formats of the
                  table / view / dstr kinds) of objects created in the same change and not in the system yet;
                  their layouts are used as if they existed
"""


def text(defn: dict, key: str, where: str, max_len: int, required: bool = True) -> str:
    v = defn.get(key)
    if v is None or str(v).strip() == "":
        if required:
            raise BuildError(f"{where}: {key} is required")
        return ""
    v = str(v)
    if len(v) > max_len:
        raise BuildError(f"{where}: {key} max {max_len} characters ({len(v)})")
    return v


def system_code(defn: dict) -> str:
    sy = str(defn.get("system_code", "55")).strip()
    if not re.fullmatch(r"[0-9A-Z]{1,4}", sy):
        raise BuildError(f"system_code {sy!r}: up to 4 letters or digits")
    return sy


def dd_item(specs, alias: str, where: str) -> dict:
    d = lookup.dd_info(specs, alias)
    if d is None:
        raise BuildError(f"{where}: data dictionary item {alias} not found")
    if d["type"] is None:
        raise BuildError(f"{where}: data dictionary item {alias} has an unsupported data type")
    return d


def lines(value, where: str) -> list[str]:
    """ER / C lines: a list of strings or one string with line breaks."""
    if isinstance(value, str):
        return value.replace("\r\n", "\n").split("\n")
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return value
    raise BuildError(f"{where}: expected a list of lines")


def source_par(defn: dict, key: str = "source_par_b64") -> Par:
    """The base PAR of a patch / clone, given as base64 (optionally with its sha256)."""
    raw = defn.get(key)
    if not raw:
        raise BuildError(f"{key} is required: the source PAR as base64")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise BuildError(f"{key} is not valid base64") from None
    want = defn.get(key.replace("_b64", "_sha256")) or defn.get("source_sha256")
    if want and hashlib.sha256(data).hexdigest() != str(want).lower():
        raise BuildError(f"{key}: sha256 differs from the given hash")
    try:
        p = read(data)
    except ParError as e:
        raise BuildError(f"{key}: {e}") from None
    if not p.object or "specs.zip" not in p.members:
        raise BuildError(f"{key}: not a PAR with manifest.xml and specs.zip")
    return p


def check_type(t: str | None, allowed: tuple, where: str) -> str:
    typ = T.er_type(t)
    if typ not in allowed:
        raise BuildError(f"{where}: type must be one of {', '.join(allowed)} (got {t!r})")
    return typ
