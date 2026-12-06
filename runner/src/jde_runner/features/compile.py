"""Build tool: generate C for NER and table event rules, compile, and link business function libraries on this
client, in the write environment's path code.

EXTENDED FEATURE "busbuild" (CompilER.dll C generation and BusBuild's command-file link; see
kernel/compile.py and docs/provenance/runner-compile.md): listed only when the policy's extended_features
holds "busbuild". Without it the developer builds in BusBuild.

The tool runs in two processes so that no client library stays loaded while BusBuild relinks:
  1. prepare (python -m jde_runner.compile_prep, with the kernel session): checks, F9860 lookup, C generation;
  2. this worker (no kernel session): compile with cl, link with BusBuild.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import guard
from ..kernel.compile import NAME, CompileError, Toolchain, generate_c, kind_of, resolve_dll
from . import ToolSpec
from .dev_read import columns, session_pathcode
from .schemas import obj

# Test hooks: PREPARE(ctx, args) -> prepare result; TOOLCHAIN(prepared, settings) -> object with compile/link;
# GENERATE(ctx, pathcode_dir, member, kind, description) -> files.
PREPARE = None
TOOLCHAIN = None
GENERATE = None
MAX_MEMBERS = 20


def settings(ctx) -> dict:
    sec = ctx.profile.section("compile")
    vcvars = str(sec.get("vcvars") or "").strip()
    if not vcvars:
        raise ctx.error('the profile needs a compile section with the path of vcvars64.bat, e.g. "compile": '
                        '{"vcvars": "C:\\\\Program Files\\\\Microsoft Visual Studio\\\\2022\\\\Professional\\\\VC'
                        '\\\\Auxiliary\\\\Build\\\\vcvars64.bat"}')
    out = {"vcvars": vcvars, "cflags": None, "timeout_seconds": 600, "read_timeout_seconds": 180}
    if sec.get("cflags") is not None:
        if not isinstance(sec["cflags"], str) or not sec["cflags"].strip():
            raise ctx.error("the profile's compile.cflags must be text")
        out["cflags"] = sec["cflags"].strip()
    for key, low, high in (("timeout_seconds", 60, 3600), ("read_timeout_seconds", 10, 600)):
        v = sec.get(key, out[key])
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not low <= v <= high:
            raise ctx.error(f"the profile's compile.{key} must be {low}-{high}")
        out[key] = v
    return out


def _members(ctx, args) -> list[str]:
    raw = args.get("members")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_MEMBERS:
        raise ctx.error(f"members: 1-{MAX_MEMBERS} business functions (B55..., N55...) or tables (F55...)")
    out = []
    for m in raw:
        name = str(m).strip().upper()
        if not NAME.fullmatch(name):
            raise ctx.error(f"bad member name {m!r}")
        if name not in out:
            out.append(name)
    return out


# -- step 1: prepare (kernel process) -----------------------------------------------------------------------------
def prepare(ctx, args) -> dict:
    env = guard.require_write_env(ctx)
    members = _members(ctx, args)
    for m in members:
        guard.require_name(ctx, m)
    cols = columns(ctx, "F9860", ["OBNM", "FUNO", "SRCLNG", "PARDLL", "MD"])
    rows = ctx.reader.rows("F9860", [("OBNM", " IN ", "|".join(members))], cols=cols)
    found = {str(r.get("OBNM", "")).strip().upper(): r for r in rows}
    missing = [m for m in members if m not in found]
    if missing:
        raise ctx.error(f"not in the object librarian (F9860): {', '.join(missing)}; install the object first")
    info = {}
    for m in members:
        r = found[m]
        try:
            kind = kind_of(str(r.get("FUNO", "")), str(r.get("SRCLNG", "")))
        except CompileError as e:
            raise ctx.error(f"{m}: {e}") from None
        info[m] = {"kind": kind, "dll": str(r.get("PARDLL", "") or "").strip().upper(),
                   "description": str(r.get("MD", "") or "").strip()}
    try:
        dll = resolve_dll(info)
    except CompileError as e:
        raise ctx.error(str(e)) from None
    system_bin = getattr(ctx.backend, "system_bin", None)
    if not system_bin:
        raise ctx.error("building needs the jdb backend of a signed-in fat client")
    pathcode = session_pathcode(ctx)
    pathcode_dir = Path(system_bin).resolve().parent.parent / pathcode
    generated = []
    for m in members:
        if info[m]["kind"] in ("ner", "ter"):
            gen = GENERATE or (lambda c, p, n, k, d: generate_c(c.backend, p, n, k, d))
            try:
                generated += gen(ctx, pathcode_dir, m, info[m]["kind"], info[m]["description"])
            except CompileError as e:
                raise ctx.error(str(e)) from None
    return {"environment": env, "pathcode": pathcode, "pathcode_dir": str(pathcode_dir),
            "system_dir": str(Path(system_bin).resolve().parent), "dll": dll, "members": info,
            "generated": generated}


def _prepare_in_child(ctx, args) -> dict:
    with tempfile.TemporaryDirectory(dir=ctx.work_dir) as tmp:
        req, res = Path(tmp) / "request.json", Path(tmp) / "result.json"
        req.write_text(json.dumps({"profile": str(ctx.profile.source), "policy": str(ctx.policy.source),
                                   "args": args}), encoding="utf-8")
        r = subprocess.run([sys.executable, "-m", "jde_runner.compile_prep", str(req), str(res)],
                           capture_output=True, text=True, errors="replace", timeout=900, env=dict(os.environ),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not res.exists():
            tail = "\n".join(l for l in (r.stdout + r.stderr).splitlines()
                             if "FileHandler" not in l and "LogUtils" not in l)[-2000:]
            raise ctx.error(f"the prepare step failed (rc {r.returncode}): {tail}")
        payload = json.loads(res.read_text(encoding="utf-8"))
    if not payload.get("ok"):
        raise ctx.error(payload.get("error") or "the prepare step failed")
    return payload["result"]


# -- step 2: compile and link (this process, no kernel) ------------------------------------------------------------
def build(ctx, args):
    members = _members(ctx, args)
    cfg = settings(ctx)
    prepared = (PREPARE or _prepare_in_child)(ctx, dict(args, members=members))
    if TOOLCHAIN is not None:
        tools = TOOLCHAIN(prepared, cfg)
    else:
        kw = {"cflags": cfg["cflags"]} if cfg["cflags"] else {}
        tools = Toolchain(Path(prepared["system_dir"]), Path(prepared["pathcode_dir"]), cfg["vcvars"],
                          backup_dir=ctx.work_dir / "compile_backup", timeout=cfg["timeout_seconds"],
                          read_timeout=cfg["read_timeout_seconds"], **kw)
    result = {"environment": prepared["environment"], "pathcode": prepared["pathcode"], "dll": prepared["dll"],
              "members": {m: prepared["members"][m]["kind"] for m in members}, "generated": prepared["generated"],
              "compiled": {}}
    compile_c = args.get("compile", True)
    try:
        if compile_c:
            for m in members:
                result["compiled"][m] = tools.compile(m)
        link = tools.link(prepared["dll"], members)
    except CompileError as e:
        result.update({"ok": False, "error": str(e)})
        return result
    result["link"] = link
    result["ok"] = link.get("status", "").startswith("success") and bool(link.get("relinked"))
    if result["ok"]:
        result["next"] = "test with jde_bsfn_call (business functions) or a run that fires the table event rules"
    return result


TOOLS = [
    ToolSpec(
        name="jde_compile",
        description=(
            "Build business functions or table event rules on this client, as BusBuild does: generate the C code "
            "of NER and table event rules from their specs, compile, and relink the library (e.g. the custom "
            "business function DLL, or JDBTRGn for table event rules). Use after jde_install reports needs_build. "
            "members must be in the confirmed scope and share one library. Returns ok, the compiler and build "
            "output, and the library backup."),
        schema=obj(["members"],
                   members={"type": "array", "maxItems": MAX_MEMBERS, "items": {"type": "string", "maxLength": 10},
                            "description": "B55..., N55... business functions, or F55... tables (event rules)"},
                   compile={"type": "boolean", "description": "false: only relink the existing object files"}),
        handler=build, access="write", action="compile", kernel=False, feature="busbuild"),
]
