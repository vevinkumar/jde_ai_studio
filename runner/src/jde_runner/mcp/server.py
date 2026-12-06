"""MCP server over stdio (JSON-RPC 2.0, one message per line)."""
from __future__ import annotations

import json
import sys
from typing import TextIO

from .. import __version__
from ..audit import Audit
from ..config import PolicyError, Policy, Profile
from ..jobs import JobManager
from .tools import ArgError, check_args, public_list, spec

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 400_000


class Server:
    def __init__(self, profile: Profile, policy: Policy, jobs: JobManager, audit: Audit,
                 include_studio: bool = False, max_text: int = MAX_TEXT):
        self.profile, self.policy, self.jobs, self.audit = profile, policy, jobs, audit
        self.include_studio, self.max_text = include_studio, max_text

    def tools(self) -> list[dict]:
        return public_list(self.policy, self.include_studio)

    # -- JSON-RPC -----------------------------------------------------------------------------------------------
    def handle(self, msg: dict) -> dict | None:
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:                      # notification
            return None
        try:
            if method == "initialize":
                asked = (msg.get("params") or {}).get("protocolVersion")
                return _ok(mid, {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                                 "capabilities": {"tools": {}},
                                 "serverInfo": {"name": "jde-runner", "version": __version__}})
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                return _ok(mid, {"tools": self.tools()})
            if method == "tools/call":
                params = msg.get("params") or {}
                return _ok(mid, self.call(params.get("name"), params.get("arguments") or {}))
            return _err(mid, -32601, f"method not found: {method}")
        except Exception as e:
            return _err(mid, -32603, f"internal error: {e}")

    # -- tools --------------------------------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> dict:
        if name == "jde_job_status":
            return self._job_status(args)
        if name == "jde_settings":
            return _tool_text({"profile": self.profile.summary(), "policy": self.policy.summary()})
        tool = spec(name)
        listed = {t["name"] for t in self.tools()}
        if tool is None or name not in listed:
            return _tool_error(f"unknown tool {name}" if tool is None else
                               f"{name} is not available here (policy mode {self.policy.mode})")
        try:
            clean = check_args(tool, args)
            wait = args.get("wait_seconds", self.profile.wait_seconds)
            if not isinstance(wait, (int, float)) or isinstance(wait, bool):
                raise ArgError("wait_seconds must be a number")
            self.policy.check_datasource(clean.get("datasource"))
            if tool.access == "write" and tool.action and self.policy.is_refused(tool.action):
                raise PolicyError(f"the local policy refuses '{tool.action}'")
        except (ArgError, PolicyError) as e:
            self.audit.record("refused", tool=name, args=args, reason=str(e))
            return _tool_error(str(e))
        job = self.jobs.submit(name, clean)
        self.audit.record("call", tool=name, args=clean, job=job.id)
        self.jobs.wait(job, wait)
        if job.status in ("done", "failed"):
            self.audit.record("result", job=job.id, status=job.status, error=job.error)
        return self._job_answer(job)

    def _job_status(self, args: dict) -> dict:
        job_id = args.get("job_id") if isinstance(args, dict) else None
        job = self.jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            return _tool_error(f"unknown job {job_id}")
        wait = args.get("wait_seconds", self.profile.wait_seconds)
        self.jobs.wait(job, wait if isinstance(wait, (int, float)) and not isinstance(wait, bool) else 0)
        return self._job_answer(job)

    def _job_answer(self, job) -> dict:
        view = job.view()
        if job.status == "failed":
            return _tool_error(json.dumps(view, ensure_ascii=False))
        if job.status != "done":
            view["hint"] = "still running: call jde_job_status with this job_id"
        return _tool_text(view.get("result") if job.status == "done" else view, self.max_text)


def _ok(mid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _tool_text(value, max_text: int = MAX_TEXT) -> dict:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if len(text) > max_text:
        return _tool_error(f"the result is {len(text)} characters; ask for fewer rows or columns")
    return {"content": [{"type": "text", "text": text}], "isError": False}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def serve(server: Server, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = _err(None, -32700, "parse error")
        else:
            reply = server.handle(msg) if isinstance(msg, dict) else _err(None, -32600, "invalid request")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
