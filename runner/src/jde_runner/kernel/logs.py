"""Runtime logs of the fat client, read-only: logging settings from jde.ini, log files, log entries.

Log formats:
  jde.log      "<pid>/<tid> <thread>  Wed Nov  4 17:55:37.252000  <source>.c368" then indented message lines,
               entries separated by a blank line (errors and warnings)
  jdedebug.log "Nov  4 18:10:12.222000 - <pid>/<tid> <thread>  <text>", one line each ([DEBUG] Output=FILE/BOTH)
  UBE log      "Oct 31 18:27:34.141000 - --UBE--[<level>]-- <text>" in the print queue as
               <report>_<version>_D<yymmdd>_T<time>.log ([UBE] UBEDebugLevel 1-6)
The logs carry no year: the file's modification year is used (a December entry in a January file goes back one
year). jde.ini is never changed here.
"""
from __future__ import annotations

import datetime as dt
import glob
import os
import re

MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
JDELOG_HEAD = re.compile(r"^(\d+)/(\d+) (.*?)\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\w{3})\s+(\d+) "
                         r"(\d\d):(\d\d):(\d\d)\.(\d+)\s+(\S+)\s*$")
LINE = re.compile(r"^(\w{3})\s+(\d+) (\d\d):(\d\d):(\d\d)\.(\d+) - (?:(\d+)/(\d+)|--UBE--\[(\d+)\]--) ?(.*)$")
ERROR = re.compile(r"\b(error|errors|fail|failed|failure|exception|invalid|unable|denied|timed? ?out|corrupt|"
                   r"not found|cannot|can't|abort\w*|terminat\w*)\b", re.I)
SINCE = re.compile(r"^(\d+)([smhd])$")
SAFE_FILE = re.compile(r"[A-Za-z0-9_.\-]{1,120}")
TAIL_BYTES = 32 << 20          # only the last 32 MB of a log file are read
MAX_TEXT = 2000                # characters of one entry in a result


class LogError(ValueError):
    """The request cannot be served (bad argument, unknown file)."""


def read_ini(path: str) -> dict:
    """{SECTION: {key_lower: (key, value)}}; comments and blank lines left out."""
    out: dict[str, dict] = {}
    sec = None
    with open(path, encoding="latin-1") as f:
        for line in f:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                sec = out.setdefault(s[1:-1].upper(), {})
            elif sec is not None and "=" in s and not s.startswith(";"):
                k, v = s.split("=", 1)
                sec[k.strip().lower()] = (k.strip(), v.strip())
    return out


def ini_value(ini: dict, section: str, key: str, default: str = "") -> str:
    return ini.get(section, {}).get(key.lower(), (key, default))[1]


def default_ini() -> str:
    return os.path.join(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows", "jde.ini")


def settings(ini_path: str, client_root: str, print_queue: str) -> dict:
    """Logging settings and folders. client_root is the client's install folder (parent of system)."""
    found = os.path.isfile(ini_path)
    ini = read_ini(ini_path) if found else {}
    logs = os.path.join(client_root, "logs") if client_root else ""
    job = ini_value(ini, "DEBUG", "JobFile", os.path.join(logs, "jde.log") if logs else "")
    dbg = ini_value(ini, "DEBUG", "DebugFile", os.path.join(logs, "jdedebug.log") if logs else "")
    output = ini_value(ini, "DEBUG", "Output", "NONE").upper()
    try:
        ube = int(ini_value(ini, "UBE", "UBEDebugLevel", "0") or 0)
    except ValueError:
        ube = 0
    return {"ini": ini_path, "ini_found": found, "log_file": job, "debug_log": dbg, "debug_output": output,
            "jdedebug": output in ("FILE", "BOTH"), "debug_level": ini_value(ini, "DEBUG", "LEVEL"),
            "keep_logs": ini_value(ini, "DEBUG", "KeepLogs"), "ube_debug_level": ube,
            "ube_save_log": ini_value(ini, "UBE", "UBESaveLogFile"),
            "log_dir": os.path.dirname(job) if job else "", "ube_log_dir": print_queue}


def since_time(text: str | None, now: dt.datetime | None = None) -> dt.datetime | None:
    if not text:
        return None
    m = SINCE.match(text.strip().lower())
    if m:
        unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
        return (now or dt.datetime.now()) - dt.timedelta(**{unit: int(m.group(1))})
    try:
        return dt.datetime.fromisoformat(text.strip())
    except ValueError:
        raise LogError(f"since {text!r}: use 30m, 2h, 1d or an ISO time (2026-11-04T17:00)") from None


def _stamp(year, mon, day, h, m, s, frac) -> dt.datetime:
    return dt.datetime(year, MONTHS.get(mon, 1), int(day), int(h), int(m), int(s), int(frac[:6].ljust(6, "0")))


def _lines(path: str):
    """Lines of the file (its tail when it is large), and whether the start was cut off."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            data = f.read()
            data = data[data.find(b"\n") + 1:]
            return data.decode("utf-8", errors="replace").splitlines(), True
        return f.read().decode("utf-8", errors="replace").splitlines(), False


def parse(path: str) -> list[dict]:
    """Entries of a jde.log, jdedebug.log or UBE log: time, pid, tid, thread, source, level, text, line."""
    mtime = dt.datetime.fromtimestamp(os.path.getmtime(path))
    year = mtime.year
    lines, cut = _lines(path)
    out: list[dict] = []
    cur = None
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        m = JDELOG_HEAD.match(line)
        if m:
            pid, tid, thread, mon, day, h, mi, s, frac, src = m.groups()
            cur = {"file": path, "line": n, "time": _stamp(year, mon, day, h, mi, s, frac), "pid": int(pid),
                   "tid": int(tid), "thread": thread.strip(), "source": src, "text": ""}
            out.append(cur)
            continue
        m = LINE.match(line)
        if m:
            mon, day, h, mi, s, frac, pid, tid, lvl, text = m.groups()
            cur = {"file": path, "line": n, "time": _stamp(year, mon, day, h, mi, s, frac), "text": text.rstrip()}
            if pid:
                cur.update(pid=int(pid), tid=int(tid))
            if lvl is not None:
                cur["level"] = int(lvl)
            out.append(cur)
            continue
        if not line.strip():
            if cur is not None and "source" in cur:
                cur = None if cur["text"] else cur
            continue
        if cur is not None:
            cur["text"] = (cur["text"] + "\n" if cur["text"] else "") + line.strip()
        else:
            out.append({"file": path, "line": n, "time": None, "text": line.strip()})
    for e in out:
        if e["time"] and e["time"].month > mtime.month:
            e["time"] = e["time"].replace(year=year - 1)
        if cut:
            e["partial_file"] = True
    return out


def keep(e: dict, since=None, grep=None, errors: bool = False) -> bool:
    if since and (e["time"] is None or e["time"] < since):
        return False
    if grep and not grep.search(e["text"]) and not grep.search(e.get("source", "")):
        return False
    return not errors or bool(ERROR.search(e["text"]))


def default_files(st: dict, debug: bool = False) -> list[str]:
    d = st["log_dir"]
    if not d:
        return []
    pats = ["jde.log", "jde_*.log", "LOCALWEB_JDE.LOG"]
    if debug:
        pats += ["jdedebug.log", "jdedebug_*.log", "LOCALWEB_JDEDEBUG.LOG"]
    found: list[str] = []
    for p in pats:
        found += glob.glob(os.path.join(d, p))
    return sorted(set(found))


def list_files(st: dict, since=None, include_empty: bool = False, max_items: int = 40) -> list[dict]:
    rows = {}
    for d, kind in ((st["log_dir"], "log"), (st["ube_log_dir"], "ube")):
        if not d or not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if not name.lower().endswith(".log"):
                continue
            p = os.path.join(d, name)
            try:
                size, mt = os.path.getsize(p), dt.datetime.fromtimestamp(os.path.getmtime(p))
            except OSError:
                continue
            if (size or include_empty) and (since is None or mt >= since):
                rows[p.lower()] = {"file": name, "kind": kind, "folder": d, "size": size,
                                   "modified": mt.isoformat(timespec="seconds")}
    out = sorted(rows.values(), key=lambda r: r["modified"], reverse=True)
    return out[:max_items] if max_items else out


def resolve_file(st: dict, name: str) -> str:
    """A log file named by its file name, in the log folder or the print queue (no paths)."""
    if not SAFE_FILE.fullmatch(name or "") or ".." in name:
        raise LogError(f"file: give a log file name from the files action, not a path ({name!r})")
    for d in (st["log_dir"], st["ube_log_dir"]):
        if d:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    raise LogError(f"no log file {name} in the log folder or the print queue")


def show(st: dict, files: list[str], since=None, grep=None, errors: bool = False, max_entries: int = 200) -> dict:
    entries: list[dict] = []
    partial = False
    for p in files:
        if since and dt.datetime.fromtimestamp(os.path.getmtime(p)) < since:
            continue
        for e in parse(p):
            partial = partial or e.get("partial_file", False)
            if keep(e, since, grep, errors):
                entries.append(e)
    entries.sort(key=lambda e: (e["time"] or dt.datetime.min, e["file"], e["line"]))
    total = len(entries)
    entries = entries[-max_entries:] if max_entries else entries
    out = []
    for e in entries:
        item = {"time": e["time"].isoformat(timespec="milliseconds") if e["time"] else None,
                "file": os.path.basename(e["file"]), "line": e["line"]}
        for k in ("pid", "tid", "thread", "source", "level"):
            if e.get(k) not in (None, ""):
                item[k] = e[k]
        item["text"] = e["text"][:MAX_TEXT]
        out.append(item)
    res = {"files": [os.path.basename(p) for p in files], "count": total, "entries": out}
    if total > len(out):
        res["truncated"] = True
    if partial:
        res["note"] = f"large files: only their last {TAIL_BYTES >> 20} MB were read"
    return res
