"""In-process fakes: a runner hub with scripted tools, a scripted model, and a demo jdekit builder."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tempfile
import threading
import time
import types
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT  # noqa: F401  (sets sys.path)
from jde_studio import kit
from jde_studio.agent import Agent
from jde_studio.store import Store

kit.ensure_path()
from jdekit import api  # noqa: E402

RUNNER = "rnr_000000000001"


def tool_def(name: str, read_only: bool = True, audience: str = "model") -> dict:
    return {"name": name, "description": f"{name} (fake)", "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False, "audience": audience}}


def ok(value) -> dict:
    return {"content": [{"type": "text", "text": value if isinstance(value, str) else json.dumps(value)}],
            "isError": False}


def err(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in sorted(files.items()):
            z.writestr(name, text)
    return buf.getvalue()


def read_zip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


# Default tool set of a runner in build mode (names and audiences as in the contract).
BUILD_TOOLS = [
    tool_def("jde_probe"), tool_def("jde_query"), tool_def("jde_dd_item"), tool_def("jde_object"),
    tool_def("jde_scope_show"), tool_def("jde_bsfn_call", read_only=False),
    tool_def("jde_scope_set", read_only=False, audience="studio"),
    tool_def("jde_spec_export", audience="studio"), tool_def("jde_central_get", audience="studio"),
    tool_def("jde_omw_restore_par", read_only=False, audience="studio"),
    tool_def("jde_omw_version_specs", read_only=False, audience="studio"),
    tool_def("jde_orch_import", read_only=False, audience="studio"),
    tool_def("jde_omw_save", read_only=False),
    tool_def("jde_job_status"),
]
READ_TOOLS = [t for t in BUILD_TOOLS if t["annotations"]["readOnlyHint"]]


class FakeHub:
    """Stands in for RunnerHub: tools() lists `tools`; call() runs handlers[name](args) -> MCP result or value."""

    def __init__(self, tools: list[dict] | None = None, handlers: dict | None = None):
        self.tool_list = list(BUILD_TOOLS if tools is None else tools)
        self.handlers = dict(handlers or {})
        self.calls: list[tuple[str, dict]] = []
        self.lock = threading.Lock()

    def tools(self, runner_id: str) -> list[dict]:
        return self.tool_list

    def online(self) -> dict:
        return {RUNNER: {"instance": "fake", "version": "0", "connected_at": 0, "tools": len(self.tool_list)}}

    def call(self, runner_id: str, tool: str, args: dict, timeout: float = 300.0,
             conversation_id: str | None = None) -> dict:
        with self.lock:
            self.calls.append((tool, args))
        h = self.handlers.get(tool)
        if h is None:
            return err(f"unknown tool {tool}")
        value = h(args)
        return value if isinstance(value, dict) and "content" in value else ok(value)

    def called(self, tool: str) -> list[dict]:
        return [a for t, a in self.calls if t == tool]


class ScriptedModel:
    """Replies in order; a step is a reply dict or a function(messages, tools) -> reply. Then a final answer."""

    def __init__(self, steps: list):
        self.steps = list(steps)
        self.offered: list[list[str]] = []
        self.seen: list[list[dict]] = []

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        self.offered.append([t["name"] for t in tools])
        self.seen.append(messages)
        self.system = system
        if not self.steps:
            return {"text": "Finished.", "tool_calls": []}
        step = self.steps.pop(0)
        return step(messages, tools) if callable(step) else step


def calls(*items) -> dict:
    """A model reply with tool calls: calls(("jde_build", {...}), ...)."""
    return {"text": "", "tool_calls": [{"id": f"c{i}_{name}", "name": name, "args": args}
                                       for i, (name, args) in enumerate(items)]}


# -- demo jdekit builder -------------------------------------------------------------------------------------------
def demo_build(definition: dict, specs) -> api.BuildResult:
    """Builds a 'PAR' (zip) from a definition: name, er (event rule lines), base table (read through specs)."""
    name = definition.get("name")
    if not name:
        raise api.BuildError("name is required")
    cols = []
    if definition.get("table"):
        cols = [c["alias"] for c in specs.table(definition["table"])["columns"]]
    dd = specs.dd(definition["dd"]) if definition.get("dd") else None
    par = make_zip({"object.txt": name, "er.txt": "\n".join(definition.get("er", [])),
                    "columns.txt": ",".join(cols)})
    kind = definition.get("_kind", "demo")
    files = {f"{name}.c": b"/* source */", f"{name}.h": b"/* header */"} if kind == "demo_bsfn" else {}
    obj = f"{name}|{definition['version']}" if kind == "demo_version" else name
    return api.BuildResult(kind=kind, object=obj, omw_type={"demo_version": "UBEVER", "demo_bsfn": "BSFN"}
                           .get(kind, "UBE"), par=par, files=files,
                           summary=[f"report {name}", f"{len(cols)} columns"] + ([f"dd {dd['alias']}"] if dd else []),
                           warnings=["demo warning"] if definition.get("warn") else [],
                           needs_build=kind == "demo_bsfn")


def demo_describe(par: bytes) -> dict:
    files = read_zip(par)
    return {"object": files.get("object.txt"), "summary": ["demo object"], "event_rules": files.get("er.txt", "")}


def demo_diff(before: bytes, after: bytes) -> str:
    a, b = read_zip(before).get("er.txt", ""), read_zip(after).get("er.txt", "")
    if a == b:
        return ""
    return "\n".join([f"- {x}" for x in a.splitlines() if x not in b.splitlines()] +
                     [f"+ {x}" for x in b.splitlines() if x not in a.splitlines()])


def demo_validate(par: bytes, specs) -> dict:
    er = read_zip(par).get("er.txt", "")
    errors = ["ER line uses an unknown variable"] if "BAD" in er else []
    return {"ok": not errors, "errors": errors, "warnings": [], "info": ["checked"]}


def demo_layouts(par: bytes, dd=None) -> dict:
    files = read_zip(par)
    name = files["object.txt"]
    return {"tables": {name: {"name": name, "columns": [{"alias": a, "seq": i, "type": "String", "length": 10,
                                                         "decimals": 0} for i, a in
                                                        enumerate(files.get("columns.txt", "").split(",")) if a],
                              "indexes": {1: ["AN8"]}, "primary_index": 1}},
            "views": {}, "ds": {}}


def fake_orch_module():
    m = types.ModuleType("jdekit.orch")

    def build(definition):
        if not definition.get("name"):
            raise ValueError("name is required")
        return make_zip({"orch.json": json.dumps(definition)})

    m.build = build
    m.lint = lambda z: {"ok": True, "errors": [], "warnings": ["no tests defined"], "info": []}
    m.inspect = lambda z: {"name": json.loads(read_zip(z)["orch.json"])["name"], "summary": ["orchestration demo"],
                           "steps": json.loads(read_zip(z)["orch.json"]).get("steps", [])}
    m.definition_help = lambda: "orchestration definition: name, steps"
    return m


def patch_jdekit(stack: ExitStack) -> None:
    """Register the demo kinds and replace the jdekit functions the Studio calls with the demo versions."""
    stack.enter_context(mock.patch.object(api, "_load", lambda: None))
    stack.enter_context(mock.patch.dict(api._BUILDERS, clear=False))
    for kind in ("demo", "demo_bsfn", "demo_version"):
        def fn(definition, specs, _kind=kind):
            return demo_build(dict(definition, _kind=_kind), specs)
        api.register(kind, f"{kind} object (test)", f"{kind}: name, er, table")(fn)
    stack.enter_context(mock.patch.object(api, "describe", demo_describe))
    stack.enter_context(mock.patch.object(api, "diff", demo_diff))
    stack.enter_context(mock.patch.object(api, "validate", demo_validate))
    stack.enter_context(mock.patch.object(api, "layouts_from_export", demo_layouts))
    stack.enter_context(mock.patch.dict(sys.modules, {"jdekit.orch": fake_orch_module()}))


def export_handler(objects: dict):
    """jde_spec_export over {name: {"er": [...], "columns": [...]}}; unknown objects fail like the runner."""
    def handler(args):
        name = args["object"].upper()
        if name not in objects:
            return err(f"{name} is not checked in to that path code")
        spec = objects[name]
        if isinstance(spec, dict) and "by_pathcode" in spec:
            spec = spec["by_pathcode"].get(args.get("pathcode", "DV920"), spec["by_pathcode"]["DV920"])
        par = make_zip({"object.txt": name, "er.txt": "\n".join(spec.get("er", [])),
                        "columns.txt": ",".join(spec.get("columns", []))})
        return {"object": name, "type": args.get("type", "UBE"), "pathcode": args.get("pathcode", "DV920"),
                "par_b64": b64(par), "sha256": sha(par), "files": ["specs.zip"]}
    return handler


OPEN_STORES: list = []


def close_all() -> None:
    while OPEN_STORES:
        OPEN_STORES.pop().close()


class Harness:
    """A store, a fake hub and an agent with a scripted model, plus helpers to wait for cards."""

    def __init__(self, steps: list, hub: FakeHub | None = None, approval: str = "writes"):
        self.dir = Path(tempfile.mkdtemp())
        self.store = Store(self.dir / "studio.db")
        OPEN_STORES.append(self.store)
        self.hub = hub or FakeHub()
        self.model = ScriptedModel(steps)
        self.agent = Agent(self.store, self.hub, self.model, approval)
        self.store._exec("INSERT INTO runners (id, name, secret, version, paired_at) VALUES (?, 'fake', ?, '0', 0)",
                         (RUNNER, "00" * 32))
        self.cid = self.store.new_conversation(RUNNER, "test")

    def say(self, text: str) -> None:
        assert self.agent.post(self.cid, text)

    def wait(self, pred, seconds: float = 20):
        end = time.time() + seconds
        while time.time() < end:
            v = pred()
            if v:
                return v
            time.sleep(0.02)
        raise AssertionError("timed out")

    def pending(self, kind: str) -> dict:
        return self.wait(lambda: next((c for c in self.store.cards(self.cid)
                                       if c["kind"] == kind and c["status"] == "pending"), None))

    def idle(self) -> list[dict]:
        self.wait(lambda: self.store.conversation(self.cid)["status"] in ("idle", "error"))
        conv = self.store.conversation(self.cid)
        assert conv["status"] == "idle", conv
        return self.store.messages(self.cid)

    def results(self) -> dict:
        return {m["name"]: m for m in self.store.messages(self.cid) if m["role"] == "tool"}
