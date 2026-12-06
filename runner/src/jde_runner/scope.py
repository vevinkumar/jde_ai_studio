"""The confirmed scope: which OMW project and which object names write tools may touch.

The Studio sets it after the developer confirms a scope card (tool jde_scope_set). It is stored in the runner's
work folder, so it survives restarts, and it is always checked against the local policy.
"""
from __future__ import annotations

import fnmatch
import json
import time
from pathlib import Path

FILE = "scope.json"


def path(work_dir: Path) -> Path:
    return work_dir / FILE


def load(work_dir: Path) -> dict:
    try:
        return json.loads(path(work_dir).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(work_dir: Path, scope: dict) -> dict:
    scope = dict(scope, confirmed_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    path(work_dir).write_text(json.dumps(scope, indent=1), encoding="utf-8")
    return scope


def name_in_scope(scope: dict, name: str) -> bool:
    """name matches one of the scope's object names or patterns (case-insensitive)."""
    n = name.strip().upper()
    return any(fnmatch.fnmatchcase(n, p.strip().upper()) for p in scope.get("names", []))
