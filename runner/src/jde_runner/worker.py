"""Worker process: run one operation against the kernel and write the result file.

Usage: python -m jde_runner.worker REQUEST.json RESULT.json
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from .config import ConfigError, load_profile
from .kernel import KernelError, open_backend
from .ops import OpError, run_op


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    result_path = Path(argv[2])
    try:
        profile = load_profile(request["profile"])
        backend = open_backend(profile)
        try:
            result = run_op(backend, profile, request["op"], request.get("args") or {})
        finally:
            backend.close()
        payload = {"ok": True, "result": result}
    except (ConfigError, KernelError, OpError) as e:
        payload = {"ok": False, "error": str(e)}
    except Exception as e:
        traceback.print_exc()
        payload = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
