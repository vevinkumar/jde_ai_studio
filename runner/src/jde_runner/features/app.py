"""Headless application runs on this client's development web client, with the local specs of the path code.

EXTENDED FEATURE "app_run" (localweb.dll launch; see webclient/launch.py and docs/provenance/runner-app.md):
listed only when the policy's extended_features holds "app_run". For applications that are already
deployed, the AIS form request (jde_ais_form) is the documented alternative.
"""
from __future__ import annotations

import re

from .. import guard
from ..webclient import AppRunError, FormSession, check_expect, redact
from . import ToolSpec
from .schemas import obj

# Test hooks: LAUNCHER(ctx, app, form, version) -> launch URL; HTTP() -> object with open(url, data=None) -> str.
LAUNCHER = None
HTTP = None

APP_RE = re.compile(r"P[A-Z0-9_]{1,9}")
FORM_RE = re.compile(r"W[A-Z0-9_]{1,10}")
VERSION_RE = re.compile(r"[A-Z0-9_]{1,10}")
ACTIONS = ("set", "click", "press", "select", "cell", "link", "tab", "expand", "collapse", "attachments", "query",
           "parallel")
MAX_STEPS = 60

STEP = {"type": "object", "description":
        "One user action. {action: set, control: <edit control title, e.g. Company_CO>, value} | "
        "{action: click, control: <check box / radio label>} | {action: press, button: <Find, Select, OK, Close, "
        "an exit label, or a control id such as 0_5>} | {action: select, row: <index or cell text>, grid?} | "
        "{action: cell, row: <index | new | cell text>, column: <grid column title>, value} | {action: link, row, "
        "column} | {action: tab, tab: <label>} | {action: expand|collapse, row} | {action: attachments} | "
        "{action: query, name: <saved query>} | {action: parallel}"}
EXPECT = {"type": "object", "description":
          "Checks on the final state: {rows: n, min_rows: n, text: [substring], row_with: [{column title: value}], "
          "no_errors: true}"}


def _launch_url(ctx, app: str, form: str, version: str) -> str:
    if LAUNCHER is not None:
        return LAUNCHER(ctx, app, form, version)
    from ..webclient.launch import compose_url
    if not getattr(ctx.backend, "system_bin", None):
        raise ctx.error("application runs need the jdb backend of a signed-in fat client")
    return compose_url(ctx.backend, ctx.profile.tools_release, app, form, version)


def _http(ctx):
    if HTTP is not None:
        return HTTP()
    from ..webclient.launch import Http
    sec = ctx.profile.section("app_run")
    proxy = sec.get("proxy", "system")
    if proxy not in ("system", "none"):
        raise ctx.error("the profile's app_run.proxy must be 'system' or 'none'")
    timeout = sec.get("timeout_seconds", 180)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 5 <= timeout <= 900:
        raise ctx.error("the profile's app_run.timeout_seconds must be 5-900")
    return Http(timeout, proxy)


def _check_steps(ctx, steps) -> list[dict]:
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise ctx.error(f"steps must be a list of at most {MAX_STEPS} actions")
    for n, s in enumerate(steps):
        if not isinstance(s, dict) or s.get("action") not in ACTIONS:
            raise ctx.error(f"steps[{n}]: action must be one of {', '.join(ACTIONS)}")
        for k, v in s.items():
            if not isinstance(v, (str, int)) or isinstance(v, bool) or len(str(v)) > 500:
                raise ctx.error(f"steps[{n}].{k}: give a text or a number of at most 500 characters")
    return steps


def _check_expect(ctx, expect) -> dict:
    if not isinstance(expect, dict):
        raise ctx.error("expect must be an object")
    unknown = set(expect) - {"rows", "min_rows", "text", "row_with", "no_errors"}
    if unknown:
        raise ctx.error(f"expect: unknown keys {sorted(unknown)}")
    for k in ("rows", "min_rows"):
        if k in expect and (not isinstance(expect[k], int) or isinstance(expect[k], bool) or expect[k] < 0):
            raise ctx.error(f"expect.{k} must be a whole number")
    if not isinstance(expect.get("text", []), list) or not isinstance(expect.get("row_with", []), list) or \
            not all(isinstance(r, dict) for r in expect.get("row_with", [])):
        raise ctx.error("expect.text is a list of texts and expect.row_with a list of {column: value}")
    return expect


def app_run(ctx, args):
    env = guard.require_write_env(ctx)
    app = str(args.get("application", "")).strip().upper()
    form = str(args.get("form", "")).strip().upper()
    version = str(args.get("version") or "").strip().upper()
    if "_" in app and not form:                              # P01012_W01012B
        app, form = app.split("_", 1)
    if not APP_RE.fullmatch(app) or not FORM_RE.fullmatch(form):
        raise ctx.error("application (e.g. P55DEMO1) and form (e.g. W55DEMO1A) are required")
    if version and not VERSION_RE.fullmatch(version):
        raise ctx.error(f"bad version {version!r}")
    steps = _check_steps(ctx, args.get("steps") or [])
    expect = _check_expect(ctx, args.get("expect") or {})
    max_rows = args.get("max_rows", 20)
    if not isinstance(max_rows, int) or isinstance(max_rows, bool) or not 1 <= max_rows <= 500:
        raise ctx.error("max_rows must be 1-500")
    every = bool(args.get("state_after_each_step"))

    try:
        url = _launch_url(ctx, app, form, version)
        run = FormSession(_http(ctx), url)
    except AppRunError as e:
        raise ctx.error(redact(str(e))) from None
    result = {"environment": env, "application": app, "form": form, "version": version or None,
              "opened": run.snapshot(max_rows), "steps": []}
    failed = None
    try:
        for n, s in enumerate(steps):
            entry = {"step": n, **s}
            try:
                run.step(s)
            except AppRunError as e:
                entry["error"] = redact(str(e))
                result["steps"].append(entry)
                failed = n
                break
            entry["form"] = run.form_oid or run.name
            if run.errors:
                entry["errors"] = run.errors
            if every:
                entry["state"] = run.snapshot(max_rows)
            result["steps"].append(entry)
    finally:
        run.logout()
    final = run.snapshot(max_rows)
    result["final"] = final
    result["forms"] = run.forms_seen
    if run.unhandled:
        result["other_events"] = {str(k): v for k, v in sorted(run.unhandled.items(), key=lambda x: str(x[0]))}
    problems = [f"step {failed} failed: {result['steps'][-1]['error']}"] if failed is not None else []
    problems += check_expect(final, expect) if failed is None else []
    result["problems"] = problems
    result["passed"] = not problems
    return result


TOOLS = [
    ToolSpec(
        name="jde_app_run",
        description=(
            "Run an interactive application form headless on this client's development web client, with the LOCAL "
            "specs of the path code, so new or changed applications can be tested before check-in. Give the "
            "application, form, optional version, the steps a user would take, and optional checks. Returns the "
            "form state when it opened, after the steps (control values, buttons, grid rows, errors) and passed. "
            "Pressing OK on an entry form saves data in the development environment. For deployed applications "
            "jde_ais_form does the same through AIS."),
        schema=obj(["application", "form"],
                   application={"type": "string", "maxLength": 22,
                                "description": "Application, e.g. P55DEMO1 (or P55DEMO1_W55DEMO1A)"},
                   form={"type": "string", "maxLength": 12, "description": "Form, e.g. W55DEMO1A"},
                   version={"type": "string", "maxLength": 10, "description": "Version (default: the form's)"},
                   steps={"type": "array", "maxItems": MAX_STEPS, "items": STEP},
                   expect=EXPECT,
                   max_rows={"type": "integer", "minimum": 1, "description": "Grid rows returned per grid (20)"},
                   state_after_each_step={"type": "boolean"}),
        handler=app_run, access="write", action="app_run", feature="app_run"),
]
