"""Checks every write tool must pass in the worker, whatever the Studio sends.

  guard.require_build(ctx)                 policy mode is "build" and the action is not refused
  guard.require_write_env(ctx)             the signed-in environment is in policy.write_environments
  guard.require_project(ctx, project)      project matches policy.project_patterns and is the confirmed project
  guard.require_name(ctx, name)            custom name (system code 55-59) and inside the confirmed scope
  guard.require_custom_table(ctx, table)   row writes only to F55-F59 tables
  guard.require_version(ctx, obj, version) a version: of a custom object in scope, or OBJ|VERSION itself in scope
  guard.require_scoped(ctx, name)          names without a system code (UDOs): in the confirmed scope
"""
from __future__ import annotations

import fnmatch
import re

from . import scope as scope_mod
from .context import Context, OpError

CUSTOM_NAME = re.compile(r"^[A-Z]{1,2}(5[5-9])[A-Z0-9_]*$")


def require_build(ctx: Context, action: str = "") -> None:
    if ctx.policy.mode != "build":
        raise OpError("the local policy is read-only (mode: read); ask the CNC administrator to allow build mode")
    if action and ctx.policy.is_refused(action):
        raise OpError(f"the local policy refuses '{action}'; a person must do it in the client")


def require_write_env(ctx: Context) -> str:
    env = (ctx.backend.session_info().get("environment") or "").strip().upper()
    allowed = {e.upper() for e in ctx.policy.write_environments}
    if not env or env not in allowed:
        raise OpError(f"writes are not allowed in environment {env or 'unknown'} "
                      f"(allowed: {', '.join(sorted(allowed)) or 'none'})")
    return env


def current_scope(ctx: Context) -> dict:
    return scope_mod.load(ctx.profile.work_dir)


def require_project(ctx: Context, project: str) -> str:
    p = (project or "").strip().upper()
    if not p:
        raise OpError("an OMW project is required")
    if not any(fnmatch.fnmatchcase(p, pat) for pat in ctx.policy.project_patterns):
        raise OpError(f"project {p} does not match the policy's project patterns "
                      f"({', '.join(ctx.policy.project_patterns) or 'none'})")
    sc = current_scope(ctx)
    if p not in {x.upper() for x in sc.get("projects", [])}:
        raise OpError(f"project {p} is not in the confirmed scope; confirm the scope first (jde_confirm_scope)")
    return p


def require_name(ctx: Context, name: str) -> str:
    n = (name or "").strip().upper()
    m = CUSTOM_NAME.match(n)
    if not m or m.group(1) not in ctx.policy.custom_system_codes:
        raise OpError(f"{n} is not a custom object name (system codes {', '.join(ctx.policy.custom_system_codes)})")
    if not scope_mod.name_in_scope(current_scope(ctx), n):
        raise OpError(f"{n} is not in the confirmed scope; confirm the scope first (jde_confirm_scope)")
    return n


def require_custom_table(ctx: Context, table: str) -> str:
    t = (table or "").strip().upper()
    if not re.fullmatch(r"F5[5-9][A-Z0-9]{1,8}", t):
        raise OpError(f"rows may only be written to custom tables F55-F59 ({t} is not one)")
    return t


def require_version(ctx: Context, obj: str, version: str) -> str:
    """Versions of custom objects follow require_name; a version of a standard object (e.g. a site version of a
    standard report) is allowed when OBJECT|VERSION itself is in the confirmed scope."""
    o, v = (obj or "").strip().upper(), (version or "").strip().upper()
    m = CUSTOM_NAME.match(o)
    if m and m.group(1) in ctx.policy.custom_system_codes:
        require_name(ctx, o)
        return o
    if not scope_mod.name_in_scope(current_scope(ctx), f"{o}|{v}"):
        raise OpError(f"version {o}|{v} is not in the confirmed scope; confirm the scope first (jde_confirm_scope)")
    return o


def require_scoped(ctx: Context, name: str) -> str:
    n = (name or "").strip().upper()
    if not n or not scope_mod.name_in_scope(current_scope(ctx), n):
        raise OpError(f"{n or 'the name'} is not in the confirmed scope; confirm the scope first (jde_confirm_scope)")
    return n
