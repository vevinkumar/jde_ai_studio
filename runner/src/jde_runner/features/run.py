"""Run tools: call a business function and run a report version on this client in the write environment; recent
batch jobs and their output files."""
from __future__ import annotations

import datetime as dt
import json
import os
import time

from .. import guard
from ..kernel import KernelError
from ..kernel import ube as ubek
from ..kernel.bsfn import RESULT, BsfnError, read_members, resolve_inputs, set_member, struct_type
from ..kernel.dev_tables import port
from ..query import QueryError
from . import ToolSpec
from .dev_read import MAX_BINARY, b64, binary, bsfn_layout, columns, function_name, object_name, print_queue
from .schemas import obj

JOB_STATUS = {"W": "waiting", "S": "in queue", "P": "processing", "D": "done", "E": "error", "H": "held"}
JOB_COLS = ["JOBNBR", "JOBSTS", "FNDFUF2", "USER", "ENHV", "EXEHOST", "JOBQUE", "SBMDATE", "SBMTIME", "ACTDATE",
            "ACTTIME"]
JOURNAL = "ube_launches.jsonl"
OUTPUT_PREFERENCE = (".pdf", ".csv", ".txt", ".xml", ".log")


def _text_value(ctx, key: str, value) -> str:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        if value is None:
            return ""
        raise ctx.error(f"inputs.{key}: give a text or number value")
    return str(value)


def error_text(ctx, code: str) -> str:
    """Title of an error message (F9203 DSCA), the default language first."""
    cols = columns(ctx, "F9203", ["LNGP", "DSCA"])
    if "DSCA" not in cols:
        return ""
    rows = ctx.reader.rows("F9203", [("DTAI", "=", code)], cols=cols)
    rows = [r for r in rows if not r.get("LNGP")] or rows
    return rows[0].get("DSCA", "") if rows else ""


# -- business function call ------------------------------------------------------------------------------------------
def bsfn_call(ctx, args):
    env = guard.require_write_env(ctx)
    function = function_name(ctx, args["function"])
    inputs = args.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise ctx.error("inputs must be an object {member: value}")
    layout = bsfn_layout(ctx, function)
    members = layout["members"]
    if not layout["ds_template"]:
        raise ctx.error(f"{function} has no data structure in F9862")
    if members is None:
        raise ctx.error(f"{function}: struct tagDS{layout['ds_template']} was not found in the client's headers nor "
                        "in the checked-in PAR; the function cannot be called from here")
    bsfn = port(ctx.backend, "bsfn")
    try:
        values = resolve_inputs(members, {k: _text_value(ctx, k, v) for k, v in inputs.items()})
        ds = struct_type(layout["ds_template"], members)()
        by_name = {m["name"]: m for m in members}
        for name, value in values.items():
            set_member(ds, by_name[name], value, bsfn.parse_numeric)
    except BsfnError as e:
        raise ctx.error(str(e)) from None
    result = bsfn.call(function, ds)
    errors = []
    for e in result.get("errors", []):
        item = dict(e)
        if item.get("code"):
            item["text"] = error_text(ctx, item["code"])
        errors.append(item)
    rc = result["return_code"]
    return {"function": function, "object": layout["object"], "environment": env, "return_code": rc,
            "result": RESULT.get(rc, str(rc)), "seconds": result.get("seconds"),
            "outputs": read_members(ds, members), "errors": errors}


# -- local UBE run ---------------------------------------------------------------------------------------------------
def _journal(ctx, entry: dict) -> None:
    with open(ctx.work_dir / JOURNAL, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _journal_entries(ctx) -> list[dict]:
    path = ctx.work_dir / JOURNAL
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def ube_launch(ctx, args):
    env = guard.require_write_env(ctx)
    report = object_name(ctx, args["report"], "report")
    version = object_name(ctx, args["version"], "version")
    if not report.startswith("R"):
        raise ctx.error(f"{report} is not a report (UBE names start with R)")
    found = ctx.reader.rows("F983051", [("PID", "=", report), ("VERS", "=", version)],
                           cols=columns(ctx, "F983051", ["PID", "VERS", "JD"]), max_rows=1)
    if not found:
        raise ctx.error(f"version {report} {version} not found in F983051")
    queue = print_queue(ctx)
    before = {f["file"] for f in ubek.print_queue_files(queue, report, version)}
    started = dt.datetime.now().isoformat(timespec="seconds")
    launch_id = f"{report}_{version}_{int(time.time() * 1000)}"
    _journal(ctx, {"id": launch_id, "phase": "start", "time": started, "report": report, "version": version,
                   "environment": env, "time_limit_seconds": ctx.profile.job_timeout_seconds})
    session = port(ctx.backend, "session")
    t0 = time.time()
    rc = port(ctx.backend, "ube").launch_local(report, version, env, session.machine_name())
    seconds = round(time.time() - t0, 1)
    new = [f for f in ubek.print_queue_files(queue, report, version) if f["file"] not in before]
    groups = ubek.runs(new)
    job = groups[0]["job"] if groups else None
    status = "failed" if not rc else ("done" if new else "done_without_output")
    _journal(ctx, {"id": launch_id, "phase": "end", "time": dt.datetime.now().isoformat(timespec="seconds"),
                   "report": report, "version": version, "return_code": rc, "status": status, "job": job,
                   "seconds": seconds})
    res = {"report": report, "version": version, "title": found[0].get("JD", ""), "environment": env,
           "where": "LOCAL", "job": job, "status": status, "return_code": rc, "seconds": seconds,
           "outputs": [{"file": f["file"], "size": f["size"]} for f in sorted(new, key=lambda f: f["file"])]}
    if not rc:
        res["note"] = "jdeLaunchUBE reported a failure; see jde_logs (show) for the client's jde.log"
    elif not new:
        res["note"] = f"no new file in the print queue {queue or '(unknown)'}"
    return res


# -- jobs and outputs ------------------------------------------------------------------------------------------------
def _server_jobs(ctx, report: str, version: str, days: int, max_rows: int) -> dict:
    ds = str(ctx.profile.section("ube").get("batch_datasource") or "").strip()
    if not ds:
        return {"note": "set ube.batch_datasource in the profile (the batch server's map data source) to list "
                        "server jobs (F986110)"}
    if not ctx.policy.datasource_allowed(ds):
        return {"datasource": ds, "note": "the batch data source is not allowed by the local policy "
                                          "(allowed_datasources)"}
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    try:
        layout = ctx.reader.layout("F986110", ds)
        cols = [c for c in JOB_COLS if c in layout]
        where = []
        if "SBMDATE" in layout and layout["SBMDATE"].type == "Date":
            where.append(f"SBMDATE>={since}")
        if report and "FNDFUF2" in layout:
            where.append(f"FNDFUF2 LIKE {report}_{version + '_' if version else ''}%")
        res = ctx.reader.run("F986110", where, cols, 0, False, ds)
    except (KernelError, QueryError) as e:
        return {"datasource": ds, "error": str(e)}
    rows = [dict((c, v) for c, v in zip(res["columns"], r) if v not in ("",)) for r in res["rows"]]
    for r in rows:
        r["status"] = JOB_STATUS.get(r.get("JOBSTS", ""), r.get("JOBSTS", ""))
    rows.sort(key=lambda r: int(r.get("JOBNBR", "0").split(".")[0] or 0), reverse=True)
    out = {"datasource": ds, "since": since, "count": len(rows),
           "jobs": rows[:max_rows]}
    if res.get("truncated"):
        out["truncated"] = True
    return out


def ube_jobs(ctx, args):
    report = object_name(ctx, args["report"], "report") if args.get("report") else ""
    version = object_name(ctx, args["version"], "version") if args.get("version") else ""
    max_rows = min(int(args.get("max_rows") or 20), 200)
    days = min(int(args.get("days") or 7), 90)
    queue = print_queue(ctx)
    local = ubek.runs(ubek.print_queue_files(queue, report, version))
    launches: dict[str, dict] = {}
    for e in _journal_entries(ctx):
        if (report and e.get("report") != report) or (version and e.get("version") != version):
            continue
        item = launches.setdefault(e.get("id", ""), {"report": e.get("report"), "version": e.get("version")})
        if e.get("phase") == "start":
            item.update(started=e.get("time"), environment=e.get("environment"))
        else:
            item.update(ended=e.get("time"), status=e.get("status"), job=e.get("job"), seconds=e.get("seconds"))
    recent = sorted(launches.values(), key=lambda x: x.get("started") or "", reverse=True)[:max_rows]
    for item in recent:
        item.setdefault("status", "no end recorded (still running, or stopped at the job time limit)")
    return {"server": _server_jobs(ctx, report, version, days, max_rows),
            "local": {"print_queue": queue, "runs": local[:max_rows], "count": len(local)},
            "launches": recent}


def ube_output(ctx, args):
    queue = print_queue(ctx)
    if not queue or not os.path.isdir(queue):
        raise ctx.error(f"the print queue {queue or '(unknown)'} is not a folder; set ube.print_queue in the profile")
    name = str(args.get("file") or "").strip()
    job = str(args.get("job") or "").strip()
    if bool(name) == bool(job):
        raise ctx.error("give either job or file")
    if name:
        if not ubek.safe_name(name):
            raise ctx.error(f"file: a file name from jde_ube_jobs, not a path ({name!r})")
        path = os.path.join(queue, name)
        if not os.path.isfile(path):
            raise ctx.error(f"no file {name} in the print queue")
    else:
        if not ubek.safe_name(job):
            raise ctx.error(f"bad job {job!r}")
        files = [f for f in ubek.print_queue_files(queue) if f["run"].upper() == job.upper()]
        kind = str(args.get("kind") or "").lower()
        if kind:
            files = [f for f in files if f["file"].lower().endswith("." + kind)]
        if not files:
            raise ctx.error(f"no output of job {job} in the print queue (server job output stays on the server)")
        rank = {ext: i for i, ext in enumerate(OUTPUT_PREFERENCE)}
        files.sort(key=lambda f: (rank.get(os.path.splitext(f["file"])[1].lower(), 99), f["file"]))
        name = files[0]["file"]
        path = os.path.join(queue, name)
    with open(path, "rb") as f:
        data = f.read(MAX_BINARY + 1)
    return {"file": name, **binary(data), "data_b64": b64(data)}


TOOLS = [
    ToolSpec("jde_bsfn_call", "CALLS a business function (jdeCallObject) in the signed-in write environment; it may "
                              "insert, update or delete data. Say which function and inputs first; prefer read and "
                              "validate functions. Inputs by member name (szSystemCode) or data item alias (SY); "
                              "numbers as text, dates YYYY-MM-DD. Returns return_code (0 ok, 1 warning, 2 error), "
                              "errors and every member value after the call.",
             obj(["function"], function={"type": "string", "maxLength": 64,
                                         "description": "Business function name, case-sensitive"},
                 inputs={"type": "object", "description": "{member name or alias: value}"}),
             bsfn_call, access="write", action="bsfn_call"),
    ToolSpec("jde_ube_launch", "RUNS a report version on this client (LOCAL) in the signed-in write environment with "
                               "its saved processing options and data selection; it may change data. Waits for the "
                               "end of the run (within the runner's job time limit) and returns the new print queue "
                               "files.",
             obj(["report", "version"], report={"type": "string", "maxLength": 10},
                 version={"type": "string", "maxLength": 10}),
             ube_launch, access="write", action="ube_launch"),
    ToolSpec("jde_ube_jobs", "Recent batch jobs: server jobs (F986110 of the batch server, when configured), local "
                             "runs in the print queue grouped by job, and the runs started by jde_ube_launch.",
             obj([], report={"type": "string", "maxLength": 10}, version={"type": "string", "maxLength": 10},
                 max_rows={"type": "integer", "minimum": 1, "description": "Jobs per list (default 20)"},
                 days={"type": "integer", "minimum": 1, "description": "Server jobs of the last N days (default 7)"}),
             ube_jobs),
    ToolSpec("jde_ube_output", "Studio only: an output file of a local run (PDF, CSV, log) from the print queue, by "
                               "job (from jde_ube_jobs) or file name.",
             obj([], job={"type": "string", "maxLength": 120}, file={"type": "string", "maxLength": 120},
                 kind={"type": "string", "enum": ["pdf", "csv", "txt", "xml", "log"],
                       "description": "With job: this file type (default: PDF, then CSV)"}),
             ube_output, audience="studio", kernel=False),
]
