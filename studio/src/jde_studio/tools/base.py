"""Studio tools: tools the agent runs in the Studio itself (generators, review, scope, developer actions).

A StudioTool's handler gets a ToolContext and the checked arguments and returns a JSON-serialisable result. Raise
ToolFailure for problems the model can fix or should report; its message is the tool result.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

JOB_POLL_SECONDS = 50
JOB_DEADLINE = 30 * 60


class ToolFailure(Exception):
    """The tool cannot do what was asked; the message says why and what to do."""


@dataclass(frozen=True)
class StudioTool:
    name: str
    description: str
    schema: dict                         # JSON schema of the arguments (type object)
    handler: Callable                    # handler(ctx, args) -> result
    writes: bool = False                 # True: an approval card is required before the handler runs
    requires: tuple = ()                 # runner tools this tool needs; "a|b" means either of them
    approval_info: Callable | None = None    # approval_info(ctx, args) -> extra fields for the approval card

    def available(self, runner_tools: set) -> bool:
        return all(any(n in runner_tools for n in r.split("|")) for r in self.requires)

    def definition(self) -> dict:
        """The tool as the model sees it (same shape as a runner's MCP tool definition)."""
        return {"name": self.name, "description": self.description, "inputSchema": self.schema,
                "annotations": {"readOnlyHint": not self.writes, "destructiveHint": False, "audience": "model",
                                "studio": True}}


def obj(required: list | None = None, **props) -> dict:
    return {"type": "object", "required": required or [], "properties": props}


def check_args(schema: dict, args: Any) -> dict:
    """Required keys, known keys and basic types; raises ToolFailure with what to fix."""
    if not isinstance(args, dict):
        raise ToolFailure("arguments must be an object")
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if args.get(key) in (None, "", [], {}):
            raise ToolFailure(f"{key} is required")
    out = {}
    for key, value in args.items():
        sp = props.get(key)
        if sp is None:
            raise ToolFailure(f"unknown argument {key}; expected {', '.join(props) or 'none'}")
        if value is None:
            continue
        _check(key, value, sp)
        out[key] = value
    return out


def _check(where: str, value, sp: dict) -> None:
    kind = sp.get("type")
    if kind == "string":
        if not isinstance(value, str) or len(value) > sp.get("maxLength", 4000):
            raise ToolFailure(f"{where} must be a string of at most {sp.get('maxLength', 4000)} characters")
        if "enum" in sp and value not in sp["enum"]:
            raise ToolFailure(f"{where} must be one of {', '.join(sp['enum'])}")
        if "pattern" in sp and not re.fullmatch(sp["pattern"], value):
            raise ToolFailure(f"{where}: {value!r} is not a valid value")
    elif kind == "array":
        if not isinstance(value, list) or len(value) > sp.get("maxItems", 200):
            raise ToolFailure(f"{where} must be a list of at most {sp.get('maxItems', 200)} items")
        for i, v in enumerate(value):
            _check(f"{where}[{i}]", v, sp.get("items", {}))
    elif kind == "object":
        if not isinstance(value, dict):
            raise ToolFailure(f"{where} must be an object")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ToolFailure(f"{where} must be true or false")
    elif kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise ToolFailure(f"{where} must be an integer")


# -- binary content ------------------------------------------------------------------------------------------------
def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_checked(b64: Any, digest: Any, what: str) -> bytes:
    """Decode base64 content and check it against its SHA-256 (hex)."""
    if not isinstance(b64, str):
        raise ToolFailure(f"{what}: the runner sent no content")
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise ToolFailure(f"{what}: the runner sent content that is not base64") from None
    if not isinstance(digest, str) or sha256(data) != digest.lower():
        raise ToolFailure(f"{what}: the content does not match its SHA-256; not used")
    return data


# -- context -------------------------------------------------------------------------------------------------------
def result_text(result: dict) -> str:
    return "\n".join(c.get("text", "") for c in (result or {}).get("content", []) if c.get("type") == "text")


def _pending_job(value) -> bool:
    return isinstance(value, dict) and isinstance(value.get("job_id"), str) and \
        value.get("status") in ("queued", "running") and "hint" in value


@dataclass
class ToolContext:
    store: Any                           # Store
    hub: Any                             # RunnerHub (tools(runner_id), call(runner_id, tool, args, ...))
    conversation_id: str
    runner_id: str
    runner_tools: set
    specs: Any                           # RunnerSpecProvider of this conversation
    ask: Callable                        # ask(kind, payload, artifact_id=None, timeout=None) -> answered card
    show: Callable                       # show(kind, payload, artifact_id=None) -> card id (does not wait)
    call_id: str = ""
    approval: dict | None = None         # the approved card, for tools with writes=True
    clock: Callable = field(default=time.time)

    def runner(self, tool: str, args: dict, timeout: float = 300.0) -> Any:
        """Call a runner tool and return its result decoded from JSON. Waits for jobs that outlast the call.
        Raises ToolFailure with the runner's message when the tool fails."""
        from ..link import RunnerOffline
        if tool not in self.runner_tools:
            raise ToolFailure(f"the runner does not offer {tool} (its policy may be read-only, or it is an older "
                              "runner version)")
        deadline = self.clock() + JOB_DEADLINE
        try:
            res = self.hub.call(self.runner_id, tool, args, timeout=timeout, conversation_id=self.conversation_id)
            value = self._decode(tool, res)
            while _pending_job(value):
                if self.clock() > deadline:
                    raise ToolFailure(f"{tool} is still running on the runner (job {value['job_id']})")
                res = self.hub.call(self.runner_id, "jde_job_status",
                                    {"job_id": value["job_id"], "wait_seconds": JOB_POLL_SECONDS},
                                    timeout=JOB_POLL_SECONDS + 60, conversation_id=self.conversation_id)
                value = self._decode(tool, res)
        except RunnerOffline as e:
            raise ToolFailure(f"runner unavailable: {e}") from None
        return value

    @staticmethod
    def _decode(tool: str, res: dict) -> Any:
        text = result_text(res)
        if not res or res.get("isError"):
            raise ToolFailure(f"{tool} failed: {text or 'no result'}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    # -- artifacts -----------------------------------------------------------------------------------------------
    def artifact(self, art_id: str) -> dict:
        art = self.store.artifact(art_id) if isinstance(art_id, str) else None
        if not art or art["runner_id"] != self.runner_id:
            raise ToolFailure(f"unknown artifact {art_id}; jde_build returns the artifact_id")
        return art

    def artifact_bytes(self, art: dict) -> bytes:
        data = self.store.artifact_data(art["id"]) or b""
        if sha256(data) != art["sha256"]:
            raise ToolFailure(f"artifact {art['id']} does not match its SHA-256; build it again")
        return data
