"""Menus and tasks (Solution Explorer / navigator): tasks (F9000), task relationships (F9001) and role variants
(F9005 / F9006) in a task view.

jde_task_tree reads a view. jde_task_create writes folders, application tasks and report tasks the way the task
application does: a new task id from GetUID (B9090002), the relationship under the parent with the view's
releases, optional hidden-for-role variant rows, and the OMW objects SE_TASK / SE_REL in the <BASE>_<NN>V
project. Nothing is transferred: OMW promotion carries the rows on.
"""
from __future__ import annotations

import re

from .. import guard
from ..context import OpError
from ..kernel.omw import omw_session
from . import ToolSpec
from .omw import audit_values, require_placement, settings, with_session
from .schemas import obj

TASK_TYPES = {"folder": "07", "app": "01", "report": "02"}       # UDC H90/TT
PROMPTS = {"blind": "1", "version": "2", "values": "3"}           # UDC 98/CD
FOLDER_TYPES = ("00", "07")
PID = "P9000"
MAX_NODES = 500
TASK_COLS = ["TASKID", "TASKNM", "LNGTASK", "TASKTYPE", "OBNM", "FMNM", "VER"]
VIEW_RE = re.compile(r"[A-Z0-9]{1,5}")


# -- reads ---------------------------------------------------------------------------------------------------------
def task_by_name(ctx, name: str) -> dict | None:
    rows = ctx.reader.rows("F9000", [("TASKNM", "=", name)], cols=TASK_COLS + ["PID"], max_rows=1)
    return rows[0] if rows else None


def children(ctx, view: str, frm: str, thr: str, parent: str) -> list[dict]:
    rows = ctx.reader.rows("F9001", [("RLTYPE", "=", view), ("FRMREL", "=", frm), ("THRREL", "=", thr),
                                     ("PARNTTSK", "=", parent)], cols=["CHILDTSK", "PRSSEQ"])
    return sorted(rows, key=lambda r: float(r.get("PRSSEQ") or 0))


def releases(ctx, view: str, parent_id: str) -> tuple[str, str]:
    """From / thru release of the view: the parent's own relationship, else any relationship of the view."""
    rows = ctx.reader.rows("F9001", [("RLTYPE", "=", view), ("CHILDTSK", "=", parent_id)],
                           cols=["FRMREL", "THRREL"], max_rows=1) if parent_id != view else []
    rows = rows or ctx.reader.rows("F9001", [("RLTYPE", "=", view)], cols=["FRMREL", "THRREL"], max_rows=1)
    if not rows:
        raise OpError(f"task view {view} has no relationships")
    return rows[0].get("FRMREL", ""), rows[0].get("THRREL", "")


def _view(args: dict) -> str:
    v = str(args.get("view") or "").strip().upper()
    if v and not VIEW_RE.fullmatch(v):
        raise OpError("view: a task view id such as 55")
    return v


def task_tree(ctx, args):
    view = _view(args)
    name = str(args.get("task") or "").strip().upper()
    depth = max(1, min(int(args.get("depth") or 2), 5))
    parent = None
    if name:
        parent = task_by_name(ctx, name)
        if parent is None:
            raise OpError(f"task {name} not found")
    if not view:
        if parent is None:
            views = ctx.reader.rows("F9000", [("TASKTYPE", "=", "00")], cols=["TASKID", "TASKNM", "LNGTASK"],
                                    max_rows=200)
            return {"note": "give view (the task view id) to see its tasks", "task_views": views}
        rels = ctx.reader.rows("F9001", [("CHILDTSK", "=", parent["TASKID"])], cols=["RLTYPE"])
        found = sorted({r.get("RLTYPE", "") for r in rels} - {""})
        if len(found) != 1:
            return {"task": name, "note": "the task is in several views or none: give view",
                    "views": found}
        view = found[0]
    pid = parent["TASKID"] if parent else view
    frm, thr = releases(ctx, view, pid)
    count = [0]

    def walk(p: str, d: int) -> list:
        out = []
        for r in children(ctx, view, frm, thr, p):
            if count[0] >= MAX_NODES:
                break
            count[0] += 1
            c = r.get("CHILDTSK", "")
            k = ctx.reader.rows("F9000", [("TASKID", "=", c)], cols=TASK_COLS, max_rows=1)
            k = k[0] if k else {}
            node = {"seq": int(float(r.get("PRSSEQ") or 0)), "name": k.get("TASKNM", ""),
                    "desc": k.get("LNGTASK", ""), "type": k.get("TASKTYPE", ""), "taskid": c}
            for col, key in (("OBNM", "app"), ("FMNM", "form"), ("VER", "version")):
                if k.get(col):
                    node[key] = k[col]
            hidden = [v for v in ctx.reader.rows("F9006", [("RLTYPE", "=", view), ("FRMREL", "=", frm),
                                                          ("THRREL", "=", thr), ("CHILDTSK", "=", c)],
                                                 cols=["VARNAME", "PARNTTSK", "VARACTIVE"])
                      if v.get("PARNTTSK", "") == p and v.get("VARACTIVE") == "N"]
            if hidden:
                node["hidden_for_roles"] = len(hidden)
            if d > 1 and node["type"] in FOLDER_TYPES:
                node["children"] = walk(c, d - 1)
            out.append(node)
        return out

    tasks = walk(pid, depth)
    return {"view": view, "parent": name or view, "from_release": frm, "thru_release": thr, "tasks": tasks,
            "truncated": count[0] >= MAX_NODES}


# -- create --------------------------------------------------------------------------------------------------------
def flatten(tasks, parent=None):
    for t in tasks:
        yield t, parent
        yield from flatten(t.get("children", []) or [], t)


def check_definition(d: dict) -> dict:
    """Checked task definition: {view, parent?, tasks: [{name, desc, type, app?, form?, version?, prompt?,
    seq?, hide_roles?, children?}]}."""
    if not isinstance(d, dict):
        raise OpError("definition is required (an object)")
    view = str(d.get("view", "")).strip().upper()
    if not VIEW_RE.fullmatch(view):
        raise OpError("definition.view must be a task view id such as 55")
    tasks = d.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise OpError("definition.tasks: a list of tasks")
    names = set()
    for t, _ in flatten(tasks):
        if not isinstance(t, dict):
            raise OpError("every task is an object")
        n = str(t.get("name", ""))
        if not re.fullmatch(r"[A-Z0-9_]{1,40}", n) or n in names:
            raise OpError(f"task name {n!r} must be unique, upper case, at most 40 characters [A-Z0-9_]")
        names.add(n)
        typ = t.get("type")
        if typ not in TASK_TYPES:
            raise OpError(f"{n}: type must be one of {', '.join(TASK_TYPES)}")
        if not t.get("desc") or len(str(t["desc"])) > 80:
            raise OpError(f"{n}: desc (1-80 characters) is required")
        app = str(t.get("app", ""))
        if typ != "folder" and not re.fullmatch(r"[PR][A-Z0-9_]{1,9}", app):
            raise OpError(f"{n}: a {typ} task needs app (P... or R..., at most 10 characters)")
        if typ == "app" and not app.startswith("P") or typ == "report" and not app.startswith("R"):
            raise OpError(f"{n}: an app task launches a P object, a report task an R object")
        if typ == "app" and t.get("form") and not re.fullmatch(r"W[A-Z0-9_]{1,9}", str(t["form"])):
            raise OpError(f"{n}: form is a form name such as W55DEMO1A")
        if t.get("version") and not re.fullmatch(r"[A-Z0-9_]{1,10}", str(t["version"])):
            raise OpError(f"{n}: version: 1-10 letters, digits or underscores")
        prompt = t.get("prompt", "version")
        if typ == "report" and prompt not in PROMPTS:
            raise OpError(f"{n}: prompt must be one of {', '.join(PROMPTS)}")
        if typ == "report" and prompt != "version" and not t.get("version"):
            raise OpError(f"{n}: prompt {prompt} needs a version")
        if t.get("children") and typ != "folder":
            raise OpError(f"{n}: only a folder has children")
        roles = t.get("hide_roles") or []
        if not isinstance(roles, list) or any(not re.fullmatch(r"[A-Z0-9_*]{1,10}", str(r)) for r in roles):
            raise OpError(f"{n}: hide_roles is a list of role names")
        if t.get("seq") is not None and not (isinstance(t["seq"], int) and 0 < t["seq"] < 100000):
            raise OpError(f"{n}: seq is a positive whole number")
    parent = str(d.get("parent") or view).strip().upper()
    return {"view": view, "parent": parent, "tasks": tasks, "names": sorted(names)}


def rel_obj(view, frm, thr, parent, child, last) -> str:
    return "|".join((view, frm, thr, parent, child, str(last)))


@with_session
def task_create(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    d = check_definition(args.get("definition"))
    require_placement(project, "SE_TASK")
    for n in d["names"]:
        guard.require_name(ctx, n)
    cfg = settings(ctx)
    view, parent = d["view"], d["parent"]
    dry = bool(args.get("definition", {}).get("dry_run"))
    if parent == view:
        pid = view
    else:
        p = task_by_name(ctx, parent)
        if p is None:
            raise OpError(f"parent task {parent} not found")
        pid = p["TASKID"]
    frm, thr = releases(ctx, view, pid)
    variants = {r.get("VARNAME", "") for r in ctx.reader.rows(
        "F9005", [("RLTYPE", "=", view), ("FRMREL", "=", frm), ("THRREL", "=", thr), ("PARNTTSK", "=", view),
                  ("CHILDTSK", "=", view)], cols=["VARNAME"])}
    for task, _ in flatten(d["tasks"]):
        if task_by_name(ctx, task["name"]):
            raise OpError(f"task {task['name']} already exists")
        bad = [r for r in task.get("hide_roles", []) or [] if r not in variants]
        if bad:
            raise OpError(f"{task['name']}: no role variant (F9005) for {', '.join(bad)} in view {view}")
    s = omw_session(ctx)
    plan = []

    def add(tasks, parent_id, top):
        seqs = [float(r.get("PRSSEQ") or 0) for r in children(ctx, view, frm, thr, parent_id)] if top else []
        nxt = int(max(seqs) if seqs else 0) + 10
        for task in tasks:
            tid = "<new task id>" if dry else s.new_task_id()
            seq = int(task.get("seq") or nxt)
            nxt = seq + 10
            plan.append((task, tid, parent_id, seq))
            add(task.get("children", []) or [], tid, False)

    add(d["tasks"], pid, True)
    stamp = None if dry else audit_values(s, PID)
    sy = ctx.policy.custom_system_codes[0]
    out = []
    for task, tid, parent_id, seq in plan:
        typ = TASK_TYPES[task["type"]]
        opcd = {"app": "1", "report": PROMPTS[task.get("prompt", "version")]}.get(task["type"], "")
        hides = list(task.get("hide_roles", []) or [])
        objs = [(tid, "SE_TASK"), (rel_obj(view, frm, thr, parent_id, tid, seq), "SE_REL")] + \
            [(rel_obj(view, frm, thr, parent_id, tid, r), "SE_REL") for r in hides]
        out.append({"name": task["name"], "taskid": tid, "type": typ, "parent": parent_id, "seq": seq,
                    "hidden_for": hides, "omw": [o for o, _ in objs]})
        if dry:
            continue
        task_sy = str(task.get("sy") or sy)
        s.tables.insert("F9000", dict(taskid=tid, tasknm=task["name"], lngtask=task["desc"], tasktype=typ,
                                      obnm=task.get("app", ""), fmnm=task.get("form", ""),
                                      ver=task.get("version", ""), opcd=opcd, sy=task_sy, syr=task_sy, **stamp),
                        strict=False)
        s.tables.insert("F9001", dict(rltype=view, frmrel=frm, thrrel=thr, parnttsk=parent_id, childtsk=tid,
                                      prsseq=seq, parcngrp=1, relactive="Y", reqoptfg="N", **stamp), strict=False)
        for r in hides:
            s.tables.insert("F9006", dict(varname=r, rltype=view, frmrel=frm, thrrel=thr, parnttsk=parent_id,
                                          childtsk=tid, varactive="N", **stamp), strict=False)
        for o, ot in objs:
            rc = s.pti("ptiOMWAddObjectToProject", project, o, ot, cfg["release"])
            if rc != 0:
                raise OpError(f"{task['name']}: rows written, but adding {ot} {o} to {project} failed (OMW rc {rc})")
    return {"project": project, "view": view, "parent": parent, "from_release": frm, "thru_release": thr,
            "dry_run": dry, "tasks": out}


TASK_DEF = {"type": "object", "description":
            "{view (task view id), parent? (task name of the folder, default the view's top), dry_run?, tasks: "
            "[{name (task name, e.g. G55DEMO1), desc, type: folder|app|report, app? (P.../R...), form?, version?, "
            "prompt? blind|version|values (reports), seq?, hide_roles? [roles], children? [tasks]}]}"}

TOOLS = [
    ToolSpec("jde_task_tree", "Tasks of a task view (menus): folders, applications and reports under the view's "
                              "top or under a task (task name), with sequence and hidden-role counts.",
             obj([], view={"type": "string", "maxLength": 5, "description": "Task view id, e.g. 55"},
                 task={"type": "string", "maxLength": 40, "description": "Task name of a folder"},
                 depth={"type": "integer", "minimum": 1, "description": "Levels to list (default 2, at most 5)"}),
             task_tree),
    ToolSpec("jde_task_create", "Create folders, application tasks and report tasks in a task view under a "
                                "parent folder, optionally hidden for roles, and add them (SE_TASK / SE_REL) to the "
                                "menu project <BASE>_<NN>V.",
             obj(["project", "definition"], project={"type": "string", "maxLength": 30}, definition=TASK_DEF),
             task_create, access="write", action="task_create"),
]
