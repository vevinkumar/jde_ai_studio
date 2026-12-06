"""Generators. Each module registers its kinds with jdekit.api.register; list them here.

Shared helpers for generators: common (definition checks, base PARs), table / view / dstr (layout_of: the layout
of a definition, used for new_objects), bsfn (member checks, F9862 rows), ube (er_splice, top_level_spans).
Application and version generators (appl*.py, version.py) are picked up when present.
"""
from __future__ import annotations

import importlib
import pkgutil

MODULES: tuple = ("table", "view", "dstr", "bsfn", "ner", "ter", "ube")

for _m in MODULES:
    importlib.import_module(f"{__name__}.{_m}")

for _info in pkgutil.iter_modules(__path__):
    if _info.name not in MODULES and (_info.name.startswith("appl") or _info.name == "version"):
        importlib.import_module(f"{__name__}.{_info.name}")
