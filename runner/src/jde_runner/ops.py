"""Run one tool in the worker process."""
from __future__ import annotations

from .context import Context, OpError
from .kernel import KernelError
from .query import QueryError

__all__ = ["OpError", "run_tool"]


def run_tool(ctx: Context, name: str, args: dict):
    from .features import registry
    spec = registry().get(name)
    if spec is None:
        raise OpError(f"unknown tool {name}")
    if spec.feature and not ctx.policy.allows_feature(spec.feature):
        raise OpError(f"{name} needs the extended feature '{spec.feature}', which the local policy does not "
                      "switch on (policy: extended_features)")
    try:
        if spec.access == "write":
            from .guard import require_build
            require_build(ctx, spec.action)
        return spec.handler(ctx, args)
    except (QueryError, KernelError, ValueError) as e:
        message = str(e)
        if message.startswith("cannot open table") and "data source" not in message:
            message += ". Check the table name: jde_find_objects searches tables by description"
        raise OpError(message) from None
    except KeyError as e:
        raise OpError(f"missing argument {e.args[0]}") from None
