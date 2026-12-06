"""Worker process: run one tool and write the result file.

Usage: python -m jde_runner.worker REQUEST.json RESULT.json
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
from .ops import run_tool


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    result_path = Path(argv[2])
    ctx = None
    try:
        profile = load_profile(request["profile"])
        policy = load_policy(request["policy"])
        ctx = Context(profile, policy, request["tool"])
        payload = {"ok": True, "result": run_tool(ctx, request["tool"], request.get("args") or {})}
    except (ConfigError, KernelError, OpError) as e:
        payload = {"ok": False, "error": str(e)}
    except Exception as e:
        traceback.print_exc()
        payload = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        if ctx is not None and not getattr(ctx, "keep_session", False):
            try:
                ctx.close()
            except Exception:
                pass
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    code = main(sys.argv)
    # The kernel's own shutdown can fault after OMW imports; the result is already written, so leave at once.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
