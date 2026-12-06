"""Access to jdekit, the object kit (generators, spec layouts, review and validation).

jdekit is a separate package. When it is not installed, the Studio finds it in the repository layout
(<repo>/jdekit/src next to <repo>/studio/src) or in the folder named by the environment variable JDEKIT_PATH
(the folder that contains the jdekit package). Setting PYTHONPATH to that folder works as well.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path

ENV_VAR = "JDEKIT_PATH"


class KitUnavailable(Exception):
    """jdekit (or one of its modules) cannot be imported."""


def _candidates() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        out.append(Path(env))
    here = Path(__file__).resolve()
    for parent in here.parents:
        out.append(parent / "jdekit" / "src")
    return out


def ensure_path() -> bool:
    """Make `import jdekit` work if it can; True when the package is importable."""
    if importlib.util.find_spec("jdekit") is not None:
        return True
    for folder in _candidates():
        if (folder / "jdekit" / "__init__.py").is_file():
            if str(folder) not in sys.path:
                sys.path.append(str(folder))
            importlib.invalidate_caches()
            return importlib.util.find_spec("jdekit") is not None
    return False


def module(name: str):
    """Import jdekit.<name> (e.g. "api", "specs", "orch"); KitUnavailable when it is not there."""
    if not ensure_path():
        raise KitUnavailable(f"jdekit is not available: install it or set {ENV_VAR} (or PYTHONPATH) to the "
                             "folder that contains the jdekit package (jdekit/src in the repository)")
    try:
        return importlib.import_module(f"jdekit.{name}")
    except ImportError as e:
        raise KitUnavailable(f"jdekit.{name} is not available: {e}") from None


def api():
    return module("api")


def orch():
    return module("orch")


ensure_path()
