"""Command line.

  python -m jde_studio serve      [--config studio.json]    web page, API and runner link
  python -m jde_studio pair-code  [--config studio.json]    one-time code to pair a runner
  python -m jde_studio runners    [--config studio.json]    paired runners
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import SettingsError, load_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jde_studio", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("serve", "pair-code", "runners"))
    ap.add_argument("--config", help="settings file (default: built-in settings with the mock model)")
    a = ap.parse_args(argv)
    try:
        settings = load_settings(a.config)
        if a.command == "serve":
            from .web import build
            server, app = build(settings)
            host = "localhost" if settings.host in ("127.0.0.1", "0.0.0.0", "::") else settings.host
            print(f"JDE AI Studio on http://{host}:{settings.port}/?token={app.token}", flush=True)
            print(f"model: {settings.model.provider} {settings.model.model or ''}  approvals: {settings.approval}",
                  flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            return 0
        from .store import Store
        store = Store(settings.data_dir / "studio.db")
        if a.command == "pair-code":
            p = store.new_pairing_code()
            print(f"{p['code']}  (valid 15 minutes, once)")
        else:
            print(json.dumps(store.runners(), indent=1))
        return 0
    except SettingsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
