"""AIS tools: sign-on check, form service requests, orchestration import into the Orchestrator Studio, test runs.

These tools use HTTP(S) only (kernel=False). Settings come from the profile's "ais" section; the password from
Windows Credential Manager (python -m jde_runner ais-login). Write tools run only against an AIS server whose
environment is a policy write environment (JDV920 counts as DV920).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re

from .. import scope as scope_mod
from ..ais import AisClient, AisError, AisSettings, StudioClient, writable
from ..ais import credentials, udo_zip
from ..ais.studio import plan
from ..context import OpError
from . import ToolSpec
from .schemas import B64, SHA256, obj

# Optional transport for every AIS call (request(method, url, headers, body, timeout) -> (status, text)); None
# means real HTTP. Tests replace it.
TRANSPORT = None

FORM_RE = re.compile(r"P[A-Z0-9]{2,9}_W[A-Z0-9]{2,10}")
VERSION_RE = re.compile(r"[A-Z0-9_]{1,10}")
CONTROL_RE = re.compile(r"[0-9]{1,5}(\[[0-9]{1,5}\])?|[0-9]{1,5}_[0-9]{1,5}")
RETURN_RE = re.compile(r"[0-9]{1,5}(_[0-9]{1,5})?(\[[0-9]{1,5}(,[0-9]{1,5})*\])?")
ORCH_NAME_RE = re.compile(r"[A-Za-z0-9_]{1,50}")
VALUE_COMMANDS = ("SetControlValue", "SetQBEValue", "SetComboValue", "SetRadioButton", "SetCheckboxValue")
ROW_COMMANDS = ("SelectRow", "UnSelectRow")
GRID_COMMANDS = ("SelectAllRows", "UnSelectAllRows")
COMMANDS = VALUE_COMMANDS + ("DoAction",) + ROW_COMMANDS + GRID_COMMANDS + ("SetGridRow",)
MAX_ROWS = 1000


# ---------------------------------------------------------------------------------------------- connection

def _settings(ctx) -> AisSettings:
    try:
        return AisSettings.from_profile(ctx.profile)
    except AisError as e:
        raise OpError(str(e)) from None


def _password(settings: AisSettings) -> str:
    try:
        return credentials.default_store().read(settings.url, settings.user) or ""
    except credentials.CredentialError as e:
        raise OpError(f"AIS password: {e}") from None


def _client(ctx, cls):
    settings = _settings(ctx)
    return cls(settings, _password(settings), TRANSPORT)


def _allowed(ctx) -> str:
    return ", ".join(ctx.policy.write_environments) or "none"


def guard_write_env(ctx, client) -> dict:
    """Before signing on for a write: the configured AIS environment and the AIS server's default environment must
    both be write environments. Returns the AIS configuration."""
    envs = ctx.policy.write_environments
    if client.environment and not writable(client.environment, envs):
        raise OpError(f"AIS environment {client.environment} is not a write environment (allowed: {_allowed(ctx)})")
    cfg = client.config()
    default = str(cfg.get("defaultEnvironment") or "").strip().upper()
    if default and not writable(default, envs):
        raise OpError(f"{client.url} is the AIS server of {default}, not of a write environment ({_allowed(ctx)}); "
                      "point ais.url at the development AIS server")
    if not client.environment:
        if not default:
            raise OpError("the AIS server reports no default environment: set ais.environment in the profile")
        client.environment = default
    return cfg


def sign_on_for_write(ctx, client) -> dict:
    info = client.login()
    if not writable(info["environment"], ctx.policy.write_environments):
        client.logout()
        raise OpError(f"signed on to {info['environment'] or 'an unknown environment'}, which is not a write "
                      f"environment (allowed: {_allowed(ctx)})")
    return info


def _ais(call, *args):
    try:
        return call(*args)
    except AisError as e:
        raise OpError(f"AIS: {e}") from None


# ---------------------------------------------------------------------------------------------- jde_ais_check

def ais_check(ctx, args):
    settings = _settings(ctx)
    try:
        password, store_problem = _password(settings), ""
    except OpError as e:
        password, store_problem = "", str(e)
    client = AisClient(settings, password, TRANSPORT)
    out = {"url": settings.url, "user": settings.user, "environment": settings.environment or None,
           "role": settings.role, "reachable": False, "sign_on": None, "warnings": []}
    if settings.insecure:
        out["warnings"].append("plain http: the password crosses the network unencrypted")
    try:
        cfg = client.config()
    except AisError as e:
        out.update(ok=False, problem=f"AIS not reachable: {e}")
        return out
    default = str(cfg.get("defaultEnvironment") or "").upper()
    out.update(reachable=True, ais_version=cfg.get("aisVersion"), default_environment=default or None,
               jas_server=cfg.get("defaultJasServer"))
    env = settings.environment or default
    out["writes_allowed"] = writable(env, ctx.policy.write_environments) and (
        not default or writable(default, ctx.policy.write_environments))
    if not password:
        out.update(ok=False, problem=store_problem or
                   "no saved AIS password: run python -m jde_runner ais-login in a terminal")
        return out
    try:
        out["sign_on"] = client.login()
    except AisError as e:
        out.update(ok=False, problem=f"sign-on failed: {e}")
        return out
    finally:
        client.logout()
    out["ok"] = True
    return out


# ---------------------------------------------------------------------------------------------- jde_ais_form

def _str(value, what: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise OpError(f"{what}: a text or number value")
    return str(value)


def _grid_id(value, what: str) -> str:
    g = str(value if value is not None else "1")
    if not re.fullmatch(r"[0-9]{1,5}(_[0-9]{1,5})?", g):
        raise OpError(f"{what}: grid must be a grid control ID such as 1")
    return g


def form_actions(actions: list) -> list:
    """Tool actions -> AIS formActions (in order).

    {"command": "SetControlValue" | "SetQBEValue" | "SetComboValue" | "SetRadioButton" | "SetCheckboxValue",
     "control": "54" or "1[19]", "value": ...}
    {"command": "DoAction", "control": "15"}
    {"command": "SelectRow" | "UnSelectRow", "grid": "1", "row": 0}
    {"command": "SelectAllRows" | "UnSelectAllRows", "grid": "1"}
    {"command": "SetGridRow", "grid": "1", "row": 0 (leave out to insert a row), "cells": {"24": value, ...}}
    """
    out = []
    for k, a in enumerate(actions or [], 1):
        what = f"action {k}"
        if not isinstance(a, dict):
            raise OpError(f"{what}: an object with a command")
        cmd = a.get("command")
        if cmd not in COMMANDS:
            raise OpError(f"{what}: command must be one of {', '.join(COMMANDS)}")
        unknown = set(a) - {"command", "control", "value", "grid", "row", "cells"}
        if unknown:
            raise OpError(f"{what}: unknown keys {sorted(unknown)}")
        if cmd in VALUE_COMMANDS or cmd == "DoAction":
            control = str(a.get("control") or "")
            if not CONTROL_RE.fullmatch(control) or (cmd == "DoAction" and "[" in control):
                raise OpError(f"{what}: control must be a control ID such as 54 (grid QBE columns as 1[19])")
            item = {"command": cmd, "controlID": control}
            if cmd in VALUE_COMMANDS:
                if "value" not in a:
                    raise OpError(f"{what}: {cmd} needs a value")
                item["value"] = _str(a["value"], what)
            out.append(item)
        elif cmd in ROW_COMMANDS:
            row = a.get("row")
            if not isinstance(row, int) or isinstance(row, bool) or row < 0:
                raise OpError(f"{what}: row must be a row number from 0")
            out.append({"command": cmd, "controlID": f"{_grid_id(a.get('grid'), what)}.{row}"})
        elif cmd in GRID_COMMANDS:
            out.append({"command": cmd, "controlID": _grid_id(a.get("grid"), what)})
        else:
            cells = a.get("cells")
            if not isinstance(cells, dict) or not cells:
                raise OpError(f"{what}: cells must map grid column IDs to values")
            events = []
            for col, value in cells.items():
                if not re.fullmatch(r"[0-9]{1,5}", str(col)):
                    raise OpError(f"{what}: grid column {col!r} must be a column ID such as 24")
                events.append({"columnID": str(col), "command": "SetGridCellValue", "value": _str(value, what)})
            grid = {"gridID": _grid_id(a.get("grid"), what)}
            row = a.get("row")
            if row is None:
                grid["gridRowInsertEvents"] = [{"gridColumnEvents": events}]
            elif isinstance(row, int) and not isinstance(row, bool) and row >= 0:
                grid["gridRowUpdateEvents"] = [{"rowNumber": row, "gridColumnEvents": events}]
            else:
                raise OpError(f"{what}: row must be a row number from 0 (leave it out to insert a row)")
            out.append({"gridAction": grid})
    return out


def form_request_body(args: dict) -> dict:
    form = str(args.get("form") or "").strip().upper()
    if not FORM_RE.fullmatch(form):
        raise OpError("form must be APPLICATION_FORM, e.g. P01012_W01012B")
    body = {"formName": form, "outputType": "GRID_DATA", "aliasNaming": True,
            "formActions": form_actions(args.get("actions") or [])}
    version = str(args.get("version") or "").strip().upper()
    if version:
        if not VERSION_RE.fullmatch(version):
            raise OpError("version must be a version name such as ZJDE0001")
        body["version"] = version
    ret = args.get("return_controls")
    if ret:
        parts = [ret] if isinstance(ret, str) else list(ret)
        ids = "|".join(p.strip() for part in parts for p in str(part).split("|") if p.strip())
        if not all(RETURN_RE.fullmatch(p) for p in ids.split("|")):
            raise OpError("return_controls: control IDs such as 54, grid columns as 1[19,20]")
        body["returnControlIDs"] = ids
    rows = args.get("max_rows", 100)
    if not isinstance(rows, int) or isinstance(rows, bool) or not 1 <= rows <= MAX_ROWS:
        raise OpError(f"max_rows must be from 1 to {MAX_ROWS}")
    body["maxPageSize"] = str(rows)
    if "find_on_entry" in args:
        body["findOnEntry"] = "true" if args["find_on_entry"] else "false"
    if args.get("service_action"):
        body["formServiceAction"] = args["service_action"]
    inputs = args.get("form_inputs") or {}
    if inputs:
        if not isinstance(inputs, dict):
            raise OpError("form_inputs maps form interconnect IDs to values")
        body["formInputs"] = [{"id": _str(k, "form_inputs"), "value": _str(v, f"form_inputs {k}")}
                              for k, v in inputs.items()]
    return body


def _shape_form(key: str, fs: dict) -> dict:
    data = fs.get("data") if isinstance(fs.get("data"), dict) else {}
    fields = {}
    for k, v in data.items():
        if k.startswith("z_") and isinstance(v, dict):
            fields[k] = {"title": v.get("title", ""), "value": v.get("value")}
            if v.get("internalValue") not in (None, v.get("value")):
                fields[k]["internal"] = v.get("internalValue")
    out = {"form": key[3:], "title": fs.get("title"), "fields": fields,
           "errors": fs.get("errors") or [], "warnings": fs.get("warnings") or []}
    grid = data.get("gridData")
    if isinstance(grid, dict):
        summary = grid.get("summary") or {}
        rows = grid.get("rowset") or []
        out["grid"] = {"columns": grid.get("columns") or {}, "rows": rows,
                       "records": summary.get("records", len(rows)), "more_records": bool(summary.get("moreRecords"))}
    return out


def shape_form_response(res: dict) -> dict:
    forms = [_shape_form(k, v) for k, v in res.items() if k.startswith("fs_") and isinstance(v, dict)]
    return {"forms": forms, "current_app": res.get("currentApp"), "sys_errors": res.get("sysErrors") or [],
            "has_errors": any(f["errors"] for f in forms) or bool(res.get("sysErrors"))}


def ais_form(ctx, args):
    body = form_request_body(args)
    client = _client(ctx, AisClient)
    _ais(guard_write_env, ctx, client)
    info = _ais(sign_on_for_write, ctx, client)
    try:
        res = _ais(client.form_request, body)
    finally:
        client.logout()
    out = {"form": body["formName"], "version": body.get("version", ""), "environment": info["environment"],
           "user": info["user"]}
    out.update(shape_form_response(res))
    return out


# ---------------------------------------------------------------------------------------------- orchestrations

def _decode(args: dict) -> bytes:
    try:
        data = base64.b64decode(args["zip_b64"], validate=True)
    except (binascii.Error, ValueError):
        raise OpError("zip_b64 is not valid base64") from None
    if hashlib.sha256(data).hexdigest() != str(args.get("sha256") or "").strip().lower():
        raise OpError("sha256 does not match the decoded zip; nothing was imported")
    return data


def _require_udo_scope(ctx, objects: list) -> None:
    sc = scope_mod.load(ctx.profile.work_dir)
    missing = [o["name"] for o in objects if not (scope_mod.name_in_scope(sc, o["name"])
                                                  or (o.get("omw") and scope_mod.name_in_scope(sc, o["omw"])))]
    if missing:
        raise OpError(f"not in the confirmed scope: {', '.join(missing)}; confirm a scope with these UDO names first")


def _upload_name(info: dict) -> str:
    return (info["orchestrations"][0] if info["orchestrations"] else info["objects"][0]["name"]) + ".zip"


def orch_import(ctx, args):
    data = _decode(args)
    try:
        info = udo_zip.read(data)
    except udo_zip.UdoZipError as e:
        raise OpError(f"zip: {e}") from None
    _require_udo_scope(ctx, info["objects"])
    overwrite, dry_run = bool(args.get("overwrite")), bool(args.get("dry_run"))
    client = _client(ctx, StudioClient)
    _ais(guard_write_env, ctx, client)
    signed = _ais(sign_on_for_write, ctx, client)
    report = {"environment": signed["environment"], "user": signed["user"], "dry_run": dry_run,
              "sha256": hashlib.sha256(data).hexdigest(), "objects": info["objects"], "imported": [], "skipped": [],
              "verify": [], "warnings": []}
    try:
        uid, files = _ais(client.upload, _upload_name(info), data)
        sel, skip = plan(files, overwrite)
        report["skipped"] = [{"file": f.get("fileName"), "reason": r} for f, r in skip]
        if dry_run:
            report["would_import"] = [f["fileName"] for f in sel]
            _ais(client.save, uid, [])          # the Studio cleans up the upload folder on an empty save
        elif sel:
            res = _ais(client.save, uid, sel)
            msgs = {f.get("fileName"): f.get("message") for f in (res.get("fileList") or []) if isinstance(f, dict)}
            report["imported"] = [{"file": f["fileName"], "result": msgs.get(f["fileName"], "submitted")} for f in sel]
            _verify(client, info, sel, report)
    finally:
        client.logout()
    bad = [v for v in report["verify"] if not v.get("found") or str(v.get("groovy", "")).startswith("MISSING")]
    report["ok"] = not bad
    report["next"] = ("test with jde_orch_run (after a re-import, Refresh Cache in the Orchestrator Studio first); "
                      "then move the UDOs into the UDO project (jde_omw_udo_move) before Request Publish")
    if report.get("renamed"):
        report["next"] = ("put the Studio's OMW names (renamed) into the definition before the next build; "
                          + report["next"])
    return report


def _verify(client, info: dict, sel: list, report: dict) -> None:
    """Read back every imported object under the OMW name the Studio gave it and check its Groovy scripts."""
    try:
        actual = client.names()
    except AisError as e:
        actual = {}
        report["warnings"].append(f"Studio UDO list: {e}")
    by_file = {o["file"].split("/")[-1].lower(): o for o in info["objects"]}
    renamed = []
    for f in sel:
        key = str(f.get("fileName") or "").lower()
        o = by_file.get(key)
        if o is None:
            continue
        omw = actual.get((o["type"], o["name"])) or o["omw"]
        v = {"name": o["name"], "type": o["type"], "omw": omw}
        if o["omw"] and omw != o["omw"]:
            renamed.append({"name": o["name"], "built": o["omw"], "studio": omw})
        try:
            _, meta = client.get(o["type"], omw)
            v["found"] = meta is not None
            for code in info["scripts"].get(key, []):
                fp = udo_zip.fingerprint(code)
                if not fp:
                    v["groovy"] = "short script, not checked"
                elif udo_zip.contains(meta, fp) or udo_zip.contains(meta, _xml_escaped(fp)):
                    v["groovy"] = "ok"
                else:
                    v["groovy"] = "MISSING: the Studio kept another script (too long or refused); open it in the Studio"
        except AisError as e:
            v["found"], v["error"] = False, str(e)
        report["verify"].append(v)
    if renamed:
        report["renamed"] = renamed


def _xml_escaped(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def mismatch(expect, actual):
    """None when actual satisfies expect, else what differs. expect: exact value (numbers also as text),
    "~regex" (full match), or {"count": n} / {"min_count": n} for an array."""
    if isinstance(actual, str) and isinstance(expect, dict) and actual.strip().startswith("["):
        try:
            actual = json.loads(actual)
        except ValueError:
            pass
    if isinstance(expect, dict):
        if not isinstance(actual, list):
            return f"expected an array, got {json.dumps(actual)[:120]}"
        if "count" in expect and len(actual) != expect["count"]:
            return f"{len(actual)} rows, expected {expect['count']}"
        if "min_count" in expect and len(actual) < expect["min_count"]:
            return f"{len(actual)} rows, expected at least {expect['min_count']}"
        return None
    if isinstance(expect, str) and expect.startswith("~"):
        try:
            ok = actual is not None and not isinstance(actual, (dict, list)) and re.fullmatch(expect[1:], str(actual),
                                                                                             re.S)
        except re.error as e:
            return f"bad regex {expect[1:]!r}: {e}"
        return None if ok else f"{json.dumps(actual)[:120]} does not match /{expect[1:]}/"
    if actual == expect or (actual is not None and not isinstance(actual, (dict, list))
                            and not isinstance(expect, bool) and str(actual) == str(expect)):
        return None
    return f"got {json.dumps(actual)[:120]}, expected {json.dumps(expect)}"


def orch_run(ctx, args):
    name = str(args.get("name") or "").strip()
    if not ORCH_NAME_RE.fullmatch(name):
        raise OpError("name must be an orchestration (UDO) name: letters, digits, _")
    inputs = args.get("inputs") or {}
    if not isinstance(inputs, dict) or not all(isinstance(k, str) and k for k in inputs):
        raise OpError("inputs maps orchestration input names to values")
    for k, v in inputs.items():
        if v is not None and not isinstance(v, (str, int, float, bool)):
            raise OpError(f"inputs.{k}: a text, number or true/false value")
    expect = args.get("expect")
    if expect is not None and not isinstance(expect, dict):
        raise OpError("expect maps outputs to expected values")
    _require_udo_scope(ctx, [{"name": name}])
    client = _client(ctx, StudioClient)
    _ais(guard_write_env, ctx, client)
    signed = _ais(sign_on_for_write, ctx, client)
    try:
        status, res, err = client.run(name, inputs)
    finally:
        client.logout()
    out = {"orchestration": name, "environment": signed["environment"], "user": signed["user"], "status": status,
           "seconds": res.get("jde__serverExecutionSeconds"),
           "response": {k: v for k, v in res.items() if not k.startswith("jde__") or k == "jde__status"},
           "note": "a test run is a real run in this environment: form requests, business functions and reports "
                   "change data; AIS may serve a cached older version until Refresh Cache in the Studio"}
    if err:
        out["error"] = err
    if expect is not None or args.get("status"):
        want = str(args.get("status") or "SUCCESS")
        problems = [] if status == want else [f"jde__status {status}, expected {want}" + (f": {err}" if err else "")]
        if status != "ERROR":
            for key, value in (expect or {}).items():
                if key not in res:
                    problems.append(f"{key}: not in the response")
                else:
                    p = mismatch(value, res[key])
                    if p:
                        problems.append(f"{key}: {p}")
        out["passed"] = not problems
        if problems:
            out["problems"] = problems
    return out


# ---------------------------------------------------------------------------------------------- tool list

ACTION = {"type": "object", "description": "One form action: {command, control, value} for SetControlValue, "
                                           "SetQBEValue (control 1[19]), SetComboValue, SetRadioButton, "
                                           "SetCheckboxValue; {command: DoAction, control} to press a button; "
                                           "{command: SelectRow|UnSelectRow, grid, row}; {command: SelectAllRows|"
                                           "UnSelectAllRows, grid}; {command: SetGridRow, grid, row (leave out to "
                                           "insert a row), cells {column ID: value}}"}

TOOLS = [
    ToolSpec("jde_ais_check", "Check the AIS server from the profile: reachable, its release and default "
                              "environment, whether writes are allowed there, and a sign-on test with the saved "
                              "password.", obj(), ais_check, kernel=False),
    ToolSpec("jde_ais_form", "Run an application form on the development AIS server (form service request), as a "
                             "user would: set field and QBE values, press buttons, select or edit grid rows, and "
                             "return the listed controls and grid rows. Use it to test applications. It changes "
                             "data when the actions save (e.g. OK on an entry form).",
             obj(["form"],
                 form={"type": "string", "maxLength": 25, "description": "APPLICATION_FORM, e.g. P01012_W01012B"},
                 version={"type": "string", "maxLength": 10, "description": "Application version (default ZJDE0001)"},
                 actions={"type": "array", "items": ACTION, "maxItems": 100,
                          "description": "Form actions in order"},
                 return_controls={"type": "string", "maxLength": 400,
                                  "description": "Controls to return: header IDs and grid columns, e.g. "
                                                 "'54|1[19,20]'"},
                 max_rows={"type": "integer", "minimum": 1, "description": "Grid rows to return (default 100)"},
                 find_on_entry={"type": "boolean", "description": "Press Find when the form opens"},
                 form_inputs={"type": "object", "description": "Form interconnect values {ID: value}"},
                 service_action={"type": "string", "enum": ["C", "R", "U", "D"],
                                 "description": "Form service action passed to the form (C, R, U, D)"}),
             ais_form, access="write", kernel=False, action="form_request"),
    ToolSpec("jde_orch_import", "Studio only: import an Orchestrator Studio zip into the development Orchestrator "
                                "Studio as the signed-in user's objects, then read every object back and check its "
                                "Groovy scripts.",
             obj(["zip_b64", "sha256"], zip_b64=B64, sha256=SHA256,
                 overwrite={"type": "boolean", "description": "Replace objects that exist as the user's own"},
                 dry_run={"type": "boolean", "description": "Upload and report the plan; import nothing"}),
             orch_import, access="write", audience="studio", kernel=False, action="orch_import"),
    ToolSpec("jde_orch_run", "Test-run an orchestration on the development AIS server as the Orchestrator Studio's "
                             "Run Orchestration does, with the given inputs. Optional expect/status compare the "
                             "response: a value, '~regex', or {count: n} / {min_count: n} for an array.",
             obj(["name"], name={"type": "string", "maxLength": 50, "description": "Orchestration (UDO) name"},
                 inputs={"type": "object", "description": "Orchestration inputs {name: value}"},
                 expect={"type": "object", "description": "Expected outputs {output: value | '~regex' | "
                                                          "{count: n} | {min_count: n}}"},
                 status={"type": "string", "maxLength": 20, "description": "Expected jde__status (default SUCCESS "
                                                                           "when expect is given)"}),
             orch_run, access="write", kernel=False, action="orch_run"),
]
