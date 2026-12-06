"""Stable entry points the Studio calls. Implementations live in the jdekit modules.

build(kind, definition, specs)  -> BuildResult       generate a new or changed object as a PAR
describe(par)                   -> dict              object, type, summary lines, event rules as text
diff(before, after)             -> str               readable change review of two PARs of one object
validate(par, specs, ref=None)  -> dict              {"ok", "errors": [...], "warnings": [...], "info": [...]}
                                                     ref = the PAR a clone or patch was made from (optional)
layouts_from_export(par, dd=None) -> dict            {"tables": {...}, "views": {...}, "ds": {...}} (SpecProvider shapes)
                                                     dd = optional callable alias -> DD item, fills column types
kinds()                         -> dict              {kind: one-line description of its definition}
definition_help(kind)           -> str               definition format of one kind, for the agent

Kinds: table, view, dstr, gt, bsfn, ner, ter, ube, ube_patch, ube_clone, ube_version, appl, appl_patch,
appl_clone, appl_version.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .specs import SpecProvider


from .errors import BuildError, ParError  # noqa: F401  (re-exported)


@dataclass
class BuildResult:
    kind: str
    object: str                     # object name, e.g. F55DEMO1, R55DEMO1, R55DEMO1|VER0001
    omw_type: str                   # OMW object type: TBLE, BSVW, DSTR, GT, BSFN, UBE, UBEVER, APPL, APPLVER
    par: bytes                      # the PAR (zip), or the version specs zip for *_version kinds
    files: dict = field(default_factory=dict)       # extra files, e.g. {"B55DEMO1.c": bytes, "B55DEMO1.h": bytes}
    summary: list = field(default_factory=list)     # short lines describing what was generated
    warnings: list = field(default_factory=list)
    needs_build: bool = False       # True for C BSFN / NER / TER: the developer compiles it in BusBuild


_BUILDERS: dict = {}     # kind -> (function(definition, specs) -> BuildResult, description, help text)


def register(kind: str, description: str, help_text: str):
    def deco(fn):
        _BUILDERS[kind] = (fn, description, help_text)
        return fn
    return deco


def _load() -> None:
    from . import builders  # noqa: F401  (modules register themselves)


def kinds() -> dict:
    _load()
    return {k: v[1] for k, v in sorted(_BUILDERS.items())}


def definition_help(kind: str) -> str:
    _load()
    if kind not in _BUILDERS:
        raise BuildError(f"unknown kind {kind!r}; known: {', '.join(sorted(_BUILDERS))}")
    return _BUILDERS[kind][2]


def build(kind: str, definition: dict, specs: SpecProvider) -> BuildResult:
    _load()
    if kind not in _BUILDERS:
        raise BuildError(f"unknown kind {kind!r}; known: {', '.join(sorted(_BUILDERS))}")
    if not isinstance(definition, dict):
        raise BuildError("definition must be a JSON object")
    try:
        return _BUILDERS[kind][0](definition, specs)
    except KeyError as e:
        raise BuildError(f"{kind} definition: missing or unknown key {e} (see definition_help({kind!r}))") from None


def describe(par: bytes) -> dict:
    from .read import describe as _describe
    return _describe(par)


def diff(before: bytes, after: bytes) -> str:
    from .read import diff as _diff
    return _diff(before, after)


def validate(par: bytes, specs: SpecProvider, ref: bytes | None = None) -> dict:
    from .validate import validate as _validate
    return _validate(par, specs, ref)


def layouts_from_export(par: bytes, dd=None) -> dict:
    from .layouts import from_export
    return from_export(par, dd)
