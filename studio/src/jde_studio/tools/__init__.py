"""Studio tools: the registry the agent offers to the model next to the runner's tools."""
from __future__ import annotations

from .base import StudioTool, ToolContext, ToolFailure, check_args
from .specs import RunnerSpecProvider

MODULES = ("build", "objects", "workflow")

_REGISTRY: dict[str, StudioTool] | None = None


def registry() -> dict[str, StudioTool]:
    global _REGISTRY
    if _REGISTRY is None:
        import importlib
        reg: dict[str, StudioTool] = {}
        for mod in MODULES:
            for tool in importlib.import_module(f"{__name__}.{mod}").TOOLS:
                if tool.name in reg:
                    raise RuntimeError(f"duplicate Studio tool {tool.name}")
                reg[tool.name] = tool
        _REGISTRY = reg
    return _REGISTRY


def available(runner_tools: set) -> list[StudioTool]:
    """The Studio tools that work with a runner offering these tools."""
    return [t for t in registry().values() if t.available(runner_tools)]


__all__ = ["StudioTool", "ToolContext", "ToolFailure", "RunnerSpecProvider", "check_args", "registry", "available"]
