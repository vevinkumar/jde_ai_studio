"""OMW tools: projects, adding, saving, copying and installing objects from PARs, versions, tables, UDOs.

Everything happens in the signed-in fat client session through PTI.dll and the spec API (kernel/omw.py). Nothing
is ever checked in, promoted, transferred or deleted: those stay with the developer in the client.

Settings: the profile section "omw" = {"save_pathcode", "save_datasource", "release"}: the save location of the
write environment (OMW Save writes the object's specs and a PAR there) and the release of the objects (E920).
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import re
from pathlib import Path

from .. import guard
from .. import naming
from .. import scope as scope_mod
from ..context import OpError
from ..kernel.omw import omw_session
from ..kernel import omw_par as par_mod
from ..kernel.omw_par import ParError
from . import ToolSpec
from .schemas import B64, NAME, SHA256, obj

RESTORE_TYPES = ("UBE", "APPL", "DSTR", "TBLE", "BSVW", "GT", "BSFN")
IMPORT_TYPES = ("BSFN",)                 # installed by OMW import (specs + source files), new ones created
COPY_TYPES = ("UBE", "APPL", "TBLE", "BSVW", "DSTR", "GT")
ADD_TYPES = tuple(t for k in ("", "N") for t in naming.TYPES[k])
UDO_STATUS = {"01": "Personal", "02": "Editing", "03": "Pending Review", "04": "Reviewing",
              "05": "Pending Approval", "06": "Approved", "07": "Pending Promote", "08": "Shared",
              "25": "Rework", "98": "Published Record Deleted", "99": "Released Reservation"}
VERSION_RE = re.compile(r"[A-Z0-9_]{1,10}")
STANDARD_VERSION = re.compile(r"(XJDE|ZJDE)\d*")
RELEASE_RE = re.compile(r"[A-Z0-9]{1,10}")


# -- shared helpers (also used by ddudc and tasks) ----------------------------------------------------------------
def settings(ctx) -> dict:
    """The profile's omw section, checked. Fails clearly when it is missing."""
    sec = ctx.profile.section("omw")
    missing = [k for k in ("save_pathcode", "save_datasource", "release") if not str(sec.get(k) or "").strip()]
    if missing:
        raise OpError(f"the profile's omw section needs {', '.join(missing)}: the save location (path code and "
                      "data source, F98230) of the write environment and the object release, e.g. "
                      '"omw": {"save_pathcode": "...", "save_datasource": "Central Objects - ...", '
                      '"release": "E920"}')
    out = {"save_pathcode": str(sec["save_pathcode"]).strip().upper(),
           "save_datasource": str(sec["save_datasource"]).strip(),
           "release": str(sec["release"]).strip().upper()}
    if not re.fullmatch(r"[A-Z0-9]{1,10}", out["save_pathcode"]) or not RELEASE_RE.fullmatch(out["release"]):
        raise OpError("the profile's omw save_pathcode and release must be 1-10 letters or digits")
    return out


def backup(ctx, name: str, tag: str, data: bytes, ext: str = "par") -> str:
    """Write a backup into the runner's work folder (files/omw_backup) and return its path."""
    folder = ctx.work_dir / "omw_backup"
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{name}_{dt.datetime.now():%Y%m%d_%H%M%S}_{tag}")
    path = folder / f"{safe}.{ext}"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"{safe}_{n}.{ext}"
    path.write_bytes(data)
    return str(path)


def has_row(ctx, table: str, datasource: str | None = None, **cols) -> bool:
    return bool(ctx.reader.rows(table, [(c, "=", v) for c, v in cols.items()], max_rows=1, datasource=datasource))


def in_project(ctx, project: str, name: str, otype: str) -> bool:
    return has_row(ctx, "F98222", OMWPRJID=project, OMWOBJID=name, OMWOT=otype)


def require_placement(project: str, otype: str) -> str:
    """The naming convention: the object type belongs in this kind of project. Returns a note or ''."""
    ok, msg = naming.check(project, otype)
    if not ok:
        raise OpError(f"naming convention: {msg}")
    return msg


def require_scoped(ctx, name: str) -> str:
    """A name without a system code (UDC SY|RT, UDO) must still be in the confirmed scope."""
    return guard.require_scoped(ctx, name)


def require_udc(ctx, system_code: str, record_type: str) -> str:
    """UDC SY|RT: a custom system code of the policy and in the confirmed scope (as SY|RT or SY/RT)."""
    sy, rt = (system_code or "").strip(), (record_type or "").strip().upper()
    if sy not in ctx.policy.custom_system_codes:
        raise OpError(f"UDC system code {sy or '?'} is not a custom system code "
                      f"({', '.join(ctx.policy.custom_system_codes)})")
    sc = guard.current_scope(ctx)
    name = f"{sy}|{rt}"
    if not (scope_mod.name_in_scope(sc, name) or scope_mod.name_in_scope(sc, f"{sy}/{rt}")):
        raise OpError(f"UDC {name} is not in the confirmed scope; confirm the scope first")
    return name


def require_object_name(ctx, name: str, otype: str) -> str:
    """guard.require_name for an OMW object id: 'REPORT|VERSION' checks the report, 'SY|RT' (UDC) the scope."""
    n = (name or "").strip().upper()
    if otype == "UDC":
        sy, sep, rt = n.partition("|")
        if not sep:
            raise OpError("a UDC object is named SY|RT, e.g. 55|DM")
        return require_udc(ctx, sy, rt)
    if otype in ("UBEVER", "APPLVER"):
        base, sep, ver = n.partition("|")
        if not sep or not VERSION_RE.fullmatch(ver):
            raise OpError("a version object is named OBJECT|VERSION, e.g. R55DEMO1|DEMO0001")
        guard.require_version(ctx, base, ver)
        return n
    return guard.require_name(ctx, n)


def audit_values(s, pid: str) -> dict:
    """Audit columns of a row written for the signed-in user: user, program, date, workstation, time."""
    now = dt.datetime.now()
    who = s.signed_in()
    return {"user": who["user"][:10], "pid": pid, "upmj": now.date(), "jobn": who["machine"][:10],
            "upmt": now.strftime("%H%M%S")}


def with_session(fn):
    """Run a handler and end the OMW session properly (see OmwSession.finish)."""
    @functools.wraps(fn)
    def handler(ctx, args):
        try:
            return fn(ctx, args)
        except ParError as e:
            raise OpError(str(e)) from None
        finally:
            s = getattr(ctx, "omw_session", None)
            if s is not None:
                s.finish()
    return handler


def _upper(args: dict, key: str) -> str:
    return str(args.get(key) or "").strip().upper()


def _otype(args: dict, allowed) -> str:
    t = _upper(args, "type")
    if t not in allowed:
        raise OpError(f"type must be one of {', '.join(allowed)}")
    return t


def _pti_ok(rc: int, what: str) -> None:
    if rc != 0:
        raise OpError(f"{what} failed (OMW rc {rc}); see the client's jde.log")


# -- read ---------------------------------------------------------------------------------------------------------
PROJECT_COLS = ["OMWPRJID", "OMWDESC", "OMWPS", "OMWTYP", "OMWSV", "SYR"]
PROJECT_OBJECT_COLS = ["OMWOBJID", "OMWOT", "OMWUSER", "OMWCHS", "OMWOST", "PATHCD"]
MAX_PROJECTS = 40


def projects(ctx, args):
    prefix = _upper(args, "prefix")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_]{1,25}", prefix):
        raise OpError("prefix: 2-26 letters, digits or underscores, e.g. PRJ100")
    rows = ctx.reader.rows("F98220", [("OMWPRJID", ">=", prefix), ("OMWPRJID", "<=", prefix + "~")],
                           cols=PROJECT_COLS)
    rows.sort(key=lambda r: r.get("OMWPRJID", ""))
    out = []
    for r in rows[:MAX_PROJECTS]:
        p = r.get("OMWPRJID", "")
        conv = naming.parse(p)
        objects = ctx.reader.rows("F98222", [("OMWPRJID", "=", p)], cols=PROJECT_OBJECT_COLS)
        for o in objects:
            ok, msg = naming.check(p, o.get("OMWOT", "")) if conv else (True, "")
            if not ok:
                o["misplaced"] = msg
        out.append({"project": p, "description": r.get("OMWDESC", ""), "status": r.get("OMWPS", ""),
                    "type": r.get("OMWTYP", ""), "severity": r.get("OMWSV", ""),
                    "convention": conv, "count": len(objects), "objects": objects})
    names = [r.get("OMWPRJID", "") for r in rows]
    nums = [m for m in (re.fullmatch(rf"{re.escape(prefix)}(\d+)[A-Z]*", n) for n in names) if m]
    next_free = None
    if nums:
        width = max(len(m.group(1)) for m in nums)
        next_free = f"{prefix}{str(max(int(m.group(1)) for m in nums) + 1).zfill(width)}"
    result = {"prefix": prefix, "count": len(rows), "truncated": len(rows) > MAX_PROJECTS, "projects": out,
              "next_free": next_free, "allowed_patterns": list(ctx.policy.project_patterns)}
    try:
        result["next_convention_projects"] = naming.next_projects(prefix, names)
    except ValueError as e:
        result["next_convention_projects"] = {"error": str(e)}
    return result


# -- projects and objects ------------------------------------------------------------------------------------------
@with_session
def project_create(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    if not naming.parse(project):
        raise OpError(f"{project} does not follow the project naming convention <BASE>_<NN>[N|V|U] "
                      "(e.g. PRJ100_01, PRJ100_01N, PRJ100_01V, PRJ100_01U)")
    desc = str(args.get("description") or "").strip()
    if not desc:
        raise OpError("description is required")
    cfg = settings(ctx)
    if has_row(ctx, "F98220", OMWPRJID=project):
        raise OpError(f"project {project} already exists")
    sec = ctx.profile.section("omw")
    ptype = str(sec.get("project_type") or "02")
    severity = str(sec.get("project_severity") or "11")
    sy = ctx.policy.custom_system_codes[0]
    s = omw_session(ctx)
    rc = s.pti("ptiOMWCreateSimpleProject", project, desc[:30], ptype, severity, sy, cfg["release"], "",
               *[""] * 10)
    _pti_ok(rc, f"creating project {project}")
    if not has_row(ctx, "F98220", OMWPRJID=project):
        raise OpError(f"project {project} was not created (no F98220 row after the call)")
    return {"project": project, "description": desc[:30], "created": True, "convention": naming.parse(project),
            "developer": s.signed_in()["user"]}


@with_session
def add_object(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    otype = _otype(args, ADD_TYPES)
    name = require_object_name(ctx, args.get("object", ""), otype)
    note = require_placement(project, otype)
    cfg = settings(ctx)
    if in_project(ctx, project, name, otype):
        return {"project": project, "object": name, "type": otype, "added": False, "note": "already in the project"}
    s = omw_session(ctx)
    _pti_ok(s.pti("ptiOMWAddObjectToProject", project, name, otype, cfg["release"]), f"adding {name} to {project}")
    out = {"project": project, "object": name, "type": otype, "added": True}
    if note:
        out["note"] = note
    return out


@with_session
def save(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    otype = _otype(args, ADD_TYPES)
    name = require_object_name(ctx, args.get("object", ""), otype)
    cfg = settings(ctx)
    if not in_project(ctx, project, name, otype):
        raise OpError(f"{name} {otype} is not an object of project {project}")
    s = omw_session(ctx)
    rc = s.pti("ptiOMWSaveObjectFromProject", project, name, otype, cfg["release"])
    _pti_ok(rc, f"saving {name}")
    return {"project": project, "object": name, "type": otype, "saved": True,
            "save_location": cfg["save_pathcode"]}


@with_session
def copy(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    otype = _otype(args, COPY_TYPES)
    source = _upper(args, "source")
    if not re.fullmatch(r"[A-Z0-9_]{2,10}", source):
        raise OpError("source: an object name of up to 10 characters")
    target = guard.require_name(ctx, args.get("target", ""))
    if len(target) > 10:
        raise OpError("target: at most 10 characters")
    desc = str(args.get("description") or "").strip()
    if not desc or len(desc) > 60:
        raise OpError("description: 1-60 characters")
    note = require_placement(project, otype)
    cfg = settings(ctx)
    if has_row(ctx, "F9860", OBNM=target):
        raise OpError(f"{target} already exists; install a PAR into it with jde_omw_restore_par instead")
    if not has_row(ctx, "F9860", OBNM=source, FUNO=otype):
        raise OpError(f"source {source} is not a {otype} object")
    sy = par_mod.default_system_code(target)
    s = omw_session(ctx)
    rc = s.pti("ptiOMWCopyOLObject", project, source, target, desc, otype, cfg["release"], sy, sy, "")
    _pti_ok(rc, f"copying {source} to {target}")
    out = {"project": project, "source": source, "target": target, "type": otype, "system_code": sy,
           "copied": True, "in_project": in_project(ctx, project, target, otype),
           "next": f"install the new specs with jde_omw_restore_par {target} {otype}; versions are not copied"}
    if note:
        out["note"] = note
    return out


# -- installing a PAR ----------------------------------------------------------------------------------------------
@with_session
def restore_par(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    otype = _otype(args, RESTORE_TYPES)
    name = guard.require_name(ctx, args.get("object", ""))
    require_placement(project, otype)
    cfg = settings(ctx)
    par = par_mod.decode_b64(args.get("par_b64", ""), args.get("sha256") or "", "par_b64")
    par_mod.check_par(par, name)
    tabs = par_mod.checked_ol_rows(par, name)
    funo = tabs["F9860"][0].get("SIFUNO", "").strip().upper()
    if funo and funo != otype:
        raise OpError(f"the PAR is a {funo} object, not {otype}")
    extra = par_mod.extra_files(name, args.get("files_b64"))
    if extra and otype not in IMPORT_TYPES:
        raise OpError("files_b64 is only for business functions (BSFN)")

    s = omw_session(ctx)
    rls, save_ds = cfg["release"], cfg["save_datasource"]
    result = {"project": project, "object": name, "type": otype, "sha256": par_mod.sha256_hex(par),
              "backups": []}

    def keep(tag: str, data: bytes, ext: str = "par") -> None:
        result["backups"].append(backup(ctx, name, tag, data, ext))

    exists = has_row(ctx, "F9860", OBNM=name)
    if not exists:
        if otype not in IMPORT_TYPES:
            raise OpError(f"{name} does not exist: create it first with jde_omw_copy from a {otype} object, "
                          "then install the PAR into it")
        result["created_rows"] = s.create_ol(name, tabs, rls)
        _pti_ok(s.pti("ptiOMWAddObjectToProject", project, name, otype, rls),
                f"object librarian rows written, but adding {name} to {project}")
        result["created"] = True
        _import(ctx, s, project, name, otype, rls, par, extra, keep, result)
    else:
        if not in_project(ctx, project, name, otype):
            raise OpError(f"{name} {otype} is not an object of project {project}; add it with jde_omw_add_object")
        result["created"] = False
        old = s.repo_get(name, rls, save_ds)
        if old:
            keep("previous_save", old)
        _pti_ok(s.pti("ptiOMWSaveObjectFromProject", project, name, otype, rls),
                f"the OMW save of the current {name} (nothing was installed)")
        current = s.repo_get(name, rls, save_ds)
        if current:
            keep("before_restore", current)
        changed = s.sync_ol(name, tabs)
        if changed:
            result["object_librarian"] = changed
        if otype in IMPORT_TYPES:
            _import(ctx, s, project, name, otype, rls, par, extra, keep, result)
        else:
            _stage_and_restore(ctx, s, project, name, otype, cfg, par, result)
            if otype in ("TBLE", "BSVW"):
                result["files"] = par_mod.place_headers(s.pathcode_dir, par,
                                                        lambda tag, data: keep(tag, data, "txt"))
    _verify_load(s, name, rls, save_ds, par, result)
    need = par_mod.build_need(otype, par)
    if need:
        result["needs_build"] = need
    return result


def _import(ctx, s, project, name, otype, rls, par, extra, keep, result) -> None:
    """OMW import of a business function PAR (local specs), its source/header files into the path code, then
    an OMW save."""
    _pti_ok(s.import_par(project, name, otype, rls, par), f"the OMW import of the {name} PAR")
    files = par_mod.par_files(par)
    files.update(extra)
    result["files"] = par_mod.place_files(s.pathcode_dir, files, lambda tag, data: keep(tag, data, "txt"))
    _pti_ok(s.pti("ptiOMWSaveObjectFromProject", project, name, otype, rls),
            f"{name} was imported, but the OMW save")


def _stage_and_restore(ctx, s, project, name, otype, cfg, par, result) -> None:
    """Make the save location's spec tables equal to the PAR, restore them into the local specs, save."""
    specs = par_mod.specs_zip(par)
    plan = par_mod.stage_plan(specs)
    for prod, obj_name, version in sorted(plan["links"]):
        for row in ctx.reader.rows("F98740", [("OBNM", "=", obj_name)], cols=["VERS", "PRDTYP", "EVSK"],
                                   datasource=cfg["save_datasource"]):
            if row.get("VERS", "") == version and str(row.get("PRDTYP", "")) == str(prod) and row.get("EVSK"):
                plan["deletes"].setdefault("GBRSPEC", set()).add((row["EVSK"],))
    order = par_mod.stage_order(plan["deletes"], plan["by_type"])
    path = Path(ctx.work_dir) / f"{name}_{dt.datetime.now():%Y%m%d_%H%M%S%f}_specs.zip"
    path.write_bytes(specs)
    try:
        result["staged"] = s.stage_specs(path, cfg["save_pathcode"], order, plan["deletes"], plan["by_type"],
                                         plan["want"])
    except Exception as e:
        raise OpError(f"{e}. The local specs are unchanged; the save location {cfg['save_pathcode']} is partly "
                      f"replaced: run jde_omw_save {name} {otype} to reset it") from None
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    _pti_ok(s.pti("ptiOMWRestoreObjectToProject", project, name, otype, cfg["release"]),
            f"the OMW restore of {name}")
    _pti_ok(s.pti("ptiOMWSaveObjectFromProject", project, name, otype, cfg["release"]),
            f"{name} was restored, but the follow-up OMW save")


def _verify_load(s, name, rls, save_ds, par, result) -> None:
    """The PAR of the follow-up save must have the input PAR's spec files and records per type."""
    saved = s.repo_get(name, rls, save_ds)
    if not saved:
        raise OpError(f"cannot verify the install: no saved PAR of {name}/{rls} in {save_ds}")
    want, got = par_mod.spec_counts(par), par_mod.spec_counts(saved)
    result["loaded"] = par_mod.count_summary(want, got)
    diffs = par_mod.count_diffs(want, got)
    if diffs:
        before = [b for b in result["backups"] if b.endswith("_before_restore.par")]
        hint = f" The state before the install is in {before[-1]}." if before else ""
        raise OpError(f"the install of {name} is incomplete; the saved object differs from the PAR: "
                      + " | ".join(diffs) + hint)
    result["verified"] = True


# -- versions ------------------------------------------------------------------------------------------------------
def _version_args(ctx, args) -> tuple[str, str]:
    version = _upper(args, "version")
    if not VERSION_RE.fullmatch(version):
        raise OpError("version: 1-10 letters, digits or underscores")
    name = guard.require_version(ctx, args.get("object", ""), version)
    if STANDARD_VERSION.fullmatch(version):
        raise OpError(f"{version}: XJDE / ZJDE versions are reserved for the standard versions")
    return name, version


@with_session
def version_create(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    name, version = _version_args(ctx, args)
    src, sep, sver = _upper(args, "from_version").partition("|")
    if not sep:
        src, sver = name, src
    if not re.fullmatch(r"[A-Z0-9_]{2,10}", src) or not VERSION_RE.fullmatch(sver):
        raise OpError("from_version: VERSION of the same object, or OBJECT|VERSION")
    desc = str(args.get("description") or "").strip()
    if not desc or len(desc) > 50:
        raise OpError("description: 1-50 characters")
    po_template = _upper(args, "po_template")
    if po_template and not re.fullmatch(r"T[A-Z0-9_]{1,9}", po_template):
        raise OpError("po_template: a processing option template name such as T55DEMO1")
    predicted = "APPLVER" if name.startswith("P") else "UBEVER"
    note = require_placement(project, predicted)
    cfg = settings(ctx)
    s = omw_session(ctx)
    otype = s.create_version(src, sver, name, version, desc, bool(args.get("no_po")), po_template)
    if otype != predicted:
        require_placement(project, otype)
    key = f"{name}|{version}"
    rc = s.pti("ptiOMWAddObjectToProject", project, key, otype, cfg["release"])
    _pti_ok(rc, f"version {key} was created, but adding it to {project}")
    out = {"project": project, "object": name, "version": version, "from": f"{src}|{sver}", "type": otype,
           "created": True}
    if note:
        out["note"] = note
    return out


@with_session
def version_specs(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    name, version = _version_args(ctx, args)
    data = par_mod.decode_b64(args.get("specs_b64", ""), args.get("sha256") or "", "specs_b64")
    content = par_mod.version_zip(data, name, version)
    keys, po = content["keys"], content["po"]
    settings(ctx)
    key = f"{name}|{version}"
    if keys:
        otype = "UBEVER"
        if not in_project(ctx, project, key, "UBEVER"):
            raise OpError(f"{key} is not a batch version (UBEVER) of project {project}; data selection and "
                          "sequencing exist for batch versions only")
    else:
        otype = next((t for t in ("UBEVER", "APPLVER") if in_project(ctx, project, key, t)), None)
        if otype is None:
            raise OpError(f"{key} is not a version (UBEVER or APPLVER) of project {project}")
    s = omw_session(ctx)
    result = {"project": project, "object": name, "version": version, "type": otype,
              "replaced_keys": [list(k) for k in keys], "records": 0, "backups": []}
    if po is not None:
        stored = s.version_po(name, version)
        if stored is None:
            raise OpError(f"version {key} not found; create it with jde_omw_version_create first")
        text, info = par_mod.merge_podata(po, *stored)
    if keys:
        path = Path(ctx.work_dir) / f"{name}_{version}_{dt.datetime.now():%Y%m%d_%H%M%S%f}_version_specs.zip"
        path.write_bytes(data)
        try:
            result["records"] = s.put_version_specs(
                name, version, path, keys,
                lambda old: result["backups"].append(backup(ctx, key, "version_specs", old, "bin")))
        finally:
            try:
                path.unlink()
            except OSError:
                pass
    if po is not None:
        old = json.dumps({"template": stored[0], "podata": stored[1]}).encode("utf-8")
        result["backups"].append(backup(ctx, key, "processing_options", old, "json"))
        s.put_version_po(name, version, info["template"], text)
        result["processing_options"] = info
    return result


# -- tables --------------------------------------------------------------------------------------------------------
@with_session
def generate_table(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    table = guard.require_name(ctx, args.get("table", ""))
    guard.require_custom_table(ctx, table)
    if not in_project(ctx, project, table, "TBLE"):
        raise OpError(f"{table} is not a table (TBLE) of project {project}")
    s = omw_session(ctx)
    if s.table_exists(table):
        raise OpError(f"{table} already exists in the database; it is not generated again (that would drop "
                      "its rows)")
    rc = s.create_table(table)
    if rc != 1:
        raise OpError(f"generating {table} failed (rc {rc}); see the client's jde.log")
    out = {"project": project, "table": table, "generated": True}
    header = s.pathcode_dir / "include64" / f"{table.lower()}.h"
    if not header.exists():
        out["note"] = (f"{header} is missing: C functions that use {table} will not compile until the table's PAR "
                       "is installed with jde_omw_restore_par")
    return out


# -- UDOs ----------------------------------------------------------------------------------------------------------
def _find_udo(ctx, key: str) -> dict:
    """F9860W row of a UDO given by UDO name (WOOBNMS) or OMW name (WOBNM)."""
    cols = ["WOBNM", "WOOBNMS", "WOTYP"]
    hits = ctx.reader.rows("F9860W", [("WOOBNMS", "=", key)], cols=cols) + \
        ctx.reader.rows("F9860W", [("WOBNM", "=", key)], cols=cols)
    hits = list({h["WOBNM"]: h for h in hits if h.get("WOBNM")}.values())
    if not hits:
        raise OpError(f"UDO {key!r} not found")
    if len(hits) > 1:
        raise OpError(f"{key!r} matches several UDOs ({', '.join(h['WOBNM'] + '/' + h.get('WOTYP', '') for h in hits)})"
                      "; give the OMW name")
    return hits[0]


def _project_allowed(ctx, project: str) -> bool:
    import fnmatch
    return any(fnmatch.fnmatchcase(project.upper(), p) for p in ctx.policy.project_patterns)


def _udo_state(ctx, u: dict, user: str, pathcode: str) -> dict:
    recs = ctx.reader.rows("F9861W", [("WOBNM", "=", u["WOBNM"])], cols=["OID", "WOUSER", "PATHCD", "WOSTATUS",
                                                                          "MODCMT"])
    prj = ctx.reader.rows("F98222", [("OMWOBJID", "=", u["WOBNM"]), ("OMWOT", "=", u.get("WOTYP", ""))],
                          cols=["OMWPRJID", "OMWPOS1", "OMWPOS2", "OMWCHS", "OMWOST"])
    records = [{"user": r.get("WOUSER", ""), "path_code": r.get("PATHCD", ""), "status": r.get("WOSTATUS", ""),
                "status_name": UDO_STATUS.get(r.get("WOSTATUS", ""), ""), "project": r.get("MODCMT", ""),
                "oid": r.get("OID", "")} for r in recs]
    projects_ = [{"project": r.get("OMWPRJID", ""), "token": r.get("OMWPOS1") == "1",
                  "checked_out": r.get("OMWCHS") == "1", "state": r.get("OMWOST", ""),
                  "inherited_from": r.get("OMWPOS2", "")} for r in prj]
    mine = next((r for r in records if r["user"] == user and r["path_code"] == pathcode), None)
    shared = next((r for r in records if r["user"] == "*PUBLIC" and r["path_code"] == pathcode), None)
    return {"omw_name": u["WOBNM"], "name": u.get("WOOBNMS", ""), "type": u.get("WOTYP", ""), "records": records,
            "projects": projects_, "mine": mine, "shared": shared}


@with_session
def udo_move(ctx, args):
    guard.require_write_env(ctx)
    target = guard.require_project(ctx, args.get("project", ""))
    conv = naming.parse(target)
    if not conv or conv["kind"] != "U":
        base = naming.project_name(conv["base"], conv["seq"], "U") if conv else "<BASE>_<NN>U"
        raise OpError(f"{target} is not a UDO project; UDOs go to {base}")
    names = [str(n).strip() for n in args.get("names") or [] if str(n).strip()]
    if not names:
        raise OpError("names: UDO names or OMW names")
    cfg = settings(ctx)
    dry = bool(args.get("dry_run"))
    if not has_row(ctx, "F98220", OMWPRJID=target):
        raise OpError(f"project {target} does not exist (jde_omw_project_create)")
    s = omw_session(ctx)
    user, pathcode = s.signed_in()["user"], s.pathcode
    udos = []
    for n in names:
        u = _find_udo(ctx, n)
        sc = guard.current_scope(ctx)
        if not any(scope_mod.name_in_scope(sc, x) for x in (n, u["WOBNM"], u.get("WOOBNMS", "")) if x):
            raise OpError(f"UDO {n} is not in the confirmed scope; confirm the scope first")
        if u.get("WOTYP", "") not in naming.UDO_TYPES:
            raise OpError(f"{u['WOBNM']}: type {u.get('WOTYP')} is not a UDO type")
        udos.append(u)
    out = []
    for u in udos:
        st = _udo_state(ctx, u, user, pathcode)
        obj, typ, mine, shared = u["WOBNM"], u["WOTYP"], st["mine"], st["shared"]
        if mine and mine["status"] != "02":
            raise OpError(f"{obj}: your record is {mine['status']} {mine['status_name']}; only Editing (02) records "
                          "are moved (withdraw a publish request first)")
        if not mine and not shared:
            raise OpError(f"{obj}: no record of {user} and not shared in {pathcode}")
        others = [p for p in st["projects"] if p["project"] != target]
        blocked = [p["project"] for p in others if (p["token"] or p["checked_out"]) and p["project"] != user
                   and not _project_allowed(ctx, p["project"])]
        if blocked:
            raise OpError(f"{obj}: token or checkout held by {', '.join(blocked)} (neither your personal project "
                          "nor allowed by the policy); move it in the client")
        here = next((p for p in st["projects"] if p["project"] == target), None)
        if mine and mine["project"] == target and here and here["token"] and here["checked_out"]:
            out.append({"omw_name": obj, "type": typ, "result": f"already in {target}"})
            continue
        remove = [p["project"] for p in others if p["project"] == user or _project_allowed(ctx, p["project"])]
        steps = ([] if here else [f"add to {target}"]) + [f"remove from {p}" for p in remove] + \
            [f"RequestCheckOut into {target}"]
        if dry:
            out.append({"omw_name": obj, "type": typ, "plan": steps})
            continue
        if not here:
            _pti_ok(s.pti("ptiOMWAddObjectToProject", target, obj, typ, cfg["release"]), f"{obj}: adding to {target}")
        for p in remove:
            _pti_ok(s.pti("ptiOMWRemoveObjectFromProject", p, obj, typ, cfg["release"]), f"{obj}: removing from {p}")
        rc = s.request_checkout((mine or shared)["oid"], obj, user, pathcode, target, typ, cfg["release"])
        after = _udo_state(ctx, u, user, pathcode)
        row = next((p for p in after["projects"] if p["project"] == target), {})
        ok = bool(after["mine"] and after["mine"]["project"] == target and row.get("token") and row.get("checked_out"))
        item = {"omw_name": obj, "type": typ, "done": steps, "ok": ok, "error": rc["error"], "record": after["mine"]}
        if not ok:
            raise OpError(f"{obj}: RequestCheckOut did not leave the token and the record in {target} (rc {rc['rc']}, "
                          f"error {rc['error'] or '-'}); done so far: {out + [item]}")
        item["next"] = f"Request Publish, then approval shares it in {target}"
        out.append(item)
    return {"project": target, "user": user, "path_code": pathcode, "dry_run": dry, "udos": out}


# -- tool list -----------------------------------------------------------------------------------------------------
PRJ = {"type": "string", "maxLength": 30, "description": "OMW project, e.g. PRJ100_01 (naming convention "
                                                           "<BASE>_<NN>[N|V|U])"}
OBJ = {"type": "string", "maxLength": 40, "description": "Object name, e.g. R55DEMO1"}
TYPE_ADD = {"type": "string", "enum": list(ADD_TYPES), "description": "OMW object type"}
FILES = {"type": "object", "description": "Business function source and header files: {'source/B55DEMO1.c': "
                                          "base64, 'include/B55DEMO1.h': base64} (or {name: {b64, sha256}})"}

TOOLS = [
    ToolSpec("jde_omw_projects", "OMW projects whose name starts with prefix (the base, e.g. PRJ100): status, type, "
                                 "objects (flagged when the naming convention puts them elsewhere), and the next "
                                 "free set of convention projects <BASE>_<NN>, _<NN>N, _<NN>V, _<NN>U.",
             obj(["prefix"], prefix=NAME), projects),
    ToolSpec("jde_omw_project_create", "Create an OMW project named by the convention <BASE>_<NN>[N|V|U], with the "
                                       "signed-in user as developer. The project must be in the confirmed scope.",
             obj(["project", "description"], project=PRJ, description={"type": "string", "maxLength": 30}),
             project_create, access="write", action="project_create"),
    ToolSpec("jde_omw_add_object", "Add an existing object to an OMW project (checked against the naming "
                                   "convention). Versions as OBJECT|VERSION (UBEVER, APPLVER), UDCs as SY|RT.",
             obj(["project", "object", "type"], project=PRJ, object=OBJ, type=TYPE_ADD),
             add_object, access="write", action="add_object"),
    ToolSpec("jde_omw_restore_par", "Studio only: install an object PAR into the project (verified by SHA-256). "
                                    "Existing objects: the previous save is backed up, the PAR's specs replace the "
                                    "object's and the load is verified. New business functions are created; their "
                                    "source and headers are placed in the path code (build them in the client).",
             obj(["project", "object", "type", "par_b64", "sha256"], project=PRJ, object=OBJ,
                 type={"type": "string", "enum": list(RESTORE_TYPES)}, par_b64=B64, sha256=SHA256,
                 files_b64=FILES),
             restore_par, access="write", audience="studio", action="restore"),
    ToolSpec("jde_omw_save", "OMW save of a project object (local specs to the save location).",
             obj(["project", "object", "type"], project=PRJ, object=OBJ, type=TYPE_ADD),
             save, access="write", action="save"),
    ToolSpec("jde_omw_copy", "Create a new object as a copy of an existing one (object librarian row, project row "
                             "and local specs; versions are not copied). Then install its own PAR.",
             obj(["project", "source", "target", "type", "description"], project=PRJ, source=OBJ, target=OBJ,
                 type={"type": "string", "enum": list(COPY_TYPES)}, description={"type": "string", "maxLength": 60}),
             copy, access="write", action="copy"),
    ToolSpec("jde_omw_version_create", "Create a batch or interactive version as a copy of an existing version "
                                       "(from_version: VERSION of the same object or OBJECT|VERSION) and add it to "
                                       "the project.",
             obj(["project", "object", "version", "from_version", "description"], project=PRJ, object=OBJ,
                 version={"type": "string", "maxLength": 10}, from_version={"type": "string", "maxLength": 21},
                 description={"type": "string", "maxLength": 50},
                 no_po={"type": "boolean", "description": "Clear the processing option template and values"},
                 po_template={"type": "string", "maxLength": 10,
                              "description": "Set this processing option template (values blank)"}),
             version_create, access="write", action="version_create"),
    ToolSpec("jde_omw_version_specs", "Studio only: install a version specs zip into a version: a batch version's "
                                      "data selection, sequencing and header records (RDASPEC), and the processing "
                                      "option values of a batch or interactive version (PODATA member; values not "
                                      "set keep their stored values). The old records and values are backed up.",
             obj(["project", "object", "version", "specs_b64", "sha256"], project=PRJ, object=OBJ,
                 version={"type": "string", "maxLength": 10}, specs_b64=B64, sha256=SHA256),
             version_specs, access="write", audience="studio", action="version_specs"),
    ToolSpec("jde_omw_generate_table", "Create a project table in the environment's database (with its indexes) "
                                       "after its PAR is installed. Refused when the table already exists.",
             obj(["project", "table"], project=PRJ, table=NAME),
             generate_table, access="write", action="generate_table"),
    ToolSpec("jde_omw_udo_move", "Move UDOs (orchestrations, service requests, rules, ...) into the UDO project "
                                 "<BASE>_<NN>U before Request Publish, so the approval shares them there. "
                                 "dry_run lists the steps only.",
             obj(["project", "names"], project=PRJ,
                 names={"type": "array", "items": NAME, "maxItems": 50, "description": "UDO names or OMW names"},
                 dry_run={"type": "boolean"}),
             udo_move, access="write", action="udo_move"),
]
