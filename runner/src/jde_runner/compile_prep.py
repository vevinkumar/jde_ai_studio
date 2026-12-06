"""Prepare step of jde_compile, in its own process with the kernel session (checks, F9860, C generation).

Usage: python -m jde_runner.compile_prep REQUEST.json RESULT.json
REQUEST: {"profile": path, "policy": path, "args": {...}}; RESULT: {"ok": true, "result": {...}} or {"ok": false,
"error": text}.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from .config import ConfigError, load_policy, load_profile
from .context import Context, OpError
from .kernel import KernelError
from .query import QueryError


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    ctx = None
    try:
        ctx = Context(load_profile(request["profile"]), load_policy(request["policy"]), "jde_compile")
        from .guard import require_build
        require_build(ctx, "compile")
        if not ctx.policy.allows_feature("busbuild"):
            raise OpError("the local policy does not switch on the extended feature 'busbuild'")
        from .features.compile import prepare
        payload = {"ok": True, "result": prepare(ctx, request.get("args") or {})}
    except (ConfigError, KernelError, OpError, QueryError) as e:
        payload = {"ok": False, "error": str(e)}
    except Exception as e:
        traceback.print_exc()
        payload = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
    Path(argv[2]).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    code = main(sys.argv)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
