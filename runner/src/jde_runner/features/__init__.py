"""Tool registry. Each feature module defines TOOLS, a list of ToolSpec.

A tool's handler runs in a worker process: handler(ctx, args) -> JSON-serialisable result. Raise
ctx.error("message") (an OpError) for problems the caller can fix.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Callable

# Feature modules, in listing order. Each must exist and define TOOLS (possibly empty).
FEATURE_MODULES = ("core", "dev_read", "run", "omw", "ddudc", "rows", "tasks", "ais", "app", "compile")


@dataclass(frozen=True)
class ToolSpec:
    name: str                      # MCP tool name, jde_*
    description: str
    schema: dict                   # JSON schema of the arguments (type object)
    handler: Callable              # handler(ctx, args)
    access: str = "read"           # "read" or "write" (write tools need policy mode "build" and pass the guard)
    audience: str = "model"        # "model": offered to agents; "studio": called by the Studio only (bulk/binary data)
    kernel: bool = True            # opens the E1 session (False for tools that only use AIS or files)
    action: str = ""               # write tools: action name checked against policy.refused_actions
    feature: str = ""              # extended feature the tool needs (config.EXTENDED_FEATURES); off unless the
                                   # policy lists it in extended_features
    extra: dict = field(default_factory=dict)


_REGISTRY: dict[str, ToolSpec] | None = None


def registry() -> dict[str, ToolSpec]:
    global _REGISTRY
    if _REGISTRY is None:
        reg: dict[str, ToolSpec] = {}
        for mod in FEATURE_MODULES:
            for spec in importlib.import_module(f"{__name__}.{mod}").TOOLS:
                if spec.name in reg:
                    raise RuntimeError(f"duplicate tool {spec.name}")
                if spec.access not in ("read", "write") or spec.audience not in ("model", "studio"):
                    raise RuntimeError(f"bad tool spec {spec.name}")
                reg[spec.name] = spec
        _REGISTRY = reg
    return _REGISTRY
