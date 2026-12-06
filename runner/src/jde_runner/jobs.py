"""Kernel jobs: one at a time, each in its own worker process with a time limit.

A worker attaches to the signed-in session, runs one operation and exits, so a kernel fault or a hang never takes
the server down. Callers wait a bounded time; a job that outlives the wait keeps running and is polled by id.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KEEP_FINISHED = 200


@dataclass
class Job:
    id: str
    op: str
    args: dict
    status: str = "queued"          # queued, running, done, failed
    result: object = None
    error: str | None = None
    log_tail: str = ""
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    _done: threading.Event = field(default_factory=threading.Event, repr=False)

    def view(self) -> dict:
        out = {"job_id": self.id, "op": self.op, "status": self.status}
        if self.started:
            out["seconds"] = round((self.finished or time.time()) - self.started, 1)
        if self.status == "done":
            out["result"] = self.result
        if self.status == "failed":
            out["error"] = self.error
            if self.log_tail:
                out["log_tail"] = self.log_tail
        return out


def worker_command(request_file: Path, result_file: Path) -> list[str]:
    return [sys.executable, "-m", "jde_runner.worker", str(request_file), str(result_file)]


class JobManager:
    def __init__(self, profile_path: Path, policy_path: Path, work_dir: Path, timeout_seconds: float,
                 command: Callable[[Path, Path], list[str]] = worker_command):
        self.profile_path = profile_path
        self.policy_path = policy_path
        self.dir = work_dir / "jobs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout_seconds
        self.command = command
        self._jobs: dict[str, Job] = {}
        self._queue: "queue.Queue[Job]" = queue.Queue()
        self._ids = itertools.count(1)
        self._prefix = time.strftime("%Y%m%d%H%M%S")
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, name="jde-jobs", daemon=True).start()

    def submit(self, op: str, args: dict) -> Job:
        job = Job(id=f"{self._prefix}-{next(self._ids)}", op=op, args=args)
        with self._lock:
            self._jobs[job.id] = job
            self._trim()
        self._queue.put(job)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def wait(self, job: Job, seconds: float) -> bool:
        return job._done.wait(max(0.0, seconds))

    def busy(self) -> bool:
        with self._lock:
            return any(j.status in ("queued", "running") for j in self._jobs.values())

    def _trim(self) -> None:
        finished = [j for j in self._jobs.values() if j.status in ("done", "failed")]
        for j in sorted(finished, key=lambda j: j.created)[:-KEEP_FINISHED or None]:
            del self._jobs[j.id]

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            try:
                self._run(job)
            except Exception as e:  # keep the loop alive whatever happens to one job
                job.status, job.error = "failed", f"runner error: {e}"
            finally:
                job.finished = time.time()
                job._done.set()

    def _run(self, job: Job) -> None:
        req = self.dir / f"{job.id}.request.json"
        res = self.dir / f"{job.id}.result.json"
        log = self.dir / f"{job.id}.log"
        req.write_text(json.dumps({"profile": str(self.profile_path), "policy": str(self.policy_path),
                                   "tool": job.op, "args": job.args}), encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(PACKAGE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        job.status, job.started = "running", time.time()
        try:
            with log.open("wb") as out:
                proc = subprocess.Popen(self.command(req, res), stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, env=env, creationflags=NO_WINDOW)
                try:
                    rc = proc.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    job.status = "failed"
                    job.error = f"stopped after {self.timeout:g} s"
                    job.log_tail = _tail(log)
                    return
            if res.exists():
                payload = json.loads(res.read_text(encoding="utf-8"))
                if payload.get("ok"):
                    job.status, job.result = "done", payload.get("result")
                else:
                    job.status, job.error = "failed", payload.get("error") or "unknown error"
            else:
                job.status, job.error = "failed", f"worker ended with code {rc} and no result"
            if job.status == "failed":
                job.log_tail = _tail(log)
        finally:
            for f in (req, res):
                try:
                    f.unlink()
                except OSError:
                    pass


# Start-up lines the E1 runtime prints in every process; they say nothing about a failure.
_NOISE = ("In FileHandler.", "In LogUtils.")


def _tail(path: Path, limit: int = 2000) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(l for l in lines if l.strip() and not l.startswith(_NOISE))[-limit:].strip()
