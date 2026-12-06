"""Command line: run the MCP server, or run one operation directly (in this process).

  python -m jde_runner serve   --profile P --policy Q                 MCP server on stdio
  python -m jde_runner pair    --profile P --policy Q --studio URL --code CODE
  python -m jde_runner connect --profile P --policy Q                 outbound link to the paired Studio
  python -m jde_runner probe   --profile P --policy Q
  python -m jde_runner columns --profile P --policy Q F0101
  python -m jde_runner query   --profile P --policy Q F0101 --where "AN8>=1000" --cols AN8,ALPH --max 20
  python -m jde_runner count   --profile P --policy Q F0101 --where "AT1=C"
  python -m jde_runner dd      --profile P --policy Q AN8 MCU
  python -m jde_runner udc     --profile P --policy Q 00 MC
  python -m jde_runner object  --profile P --policy Q P0101 --versions
  python -m jde_runner project --profile P --policy Q PRJ123_01
  python -m jde_runner where   --profile P --policy Q F0101 [--kind object|data_item|function] [--uses]
  python -m jde_runner ais-login --profile P --policy Q              save the AIS password (asks for it)
  python -m jde_runner ais-check --profile P --policy Q              AIS reachable, sign-on works
"""
from __future__ import annotations

import argparse
import json
import sys

from .audit import Audit
from .config import ConfigError, PolicyError, load_policy, load_profile
from .kernel import KernelError, open_backend
from .context import Context, OpError
from .ops import run_tool
from .probe import kernel_checks, static_checks, summarize

COMMANDS = ("serve", "pair", "connect", "probe", "columns", "query", "count", "dd", "udc", "object", "project", "where",
            "ais-login", "ais-check")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="jde_runner", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--where", action="append", default=[])
    ap.add_argument("--cols")
    ap.add_argument("--max", type=int, default=0, help="query: rows; where: listed objects (default 100)")
    ap.add_argument("--datasource")
    ap.add_argument("--versions", action="store_true")
    ap.add_argument("--codes")
    ap.add_argument("--kind", default="object", choices=("object", "data_item", "function"))
    ap.add_argument("--uses", action="store_true")
    ap.add_argument("--studio", help="pair: Studio URL, e.g. http://studio-host:8700")
    ap.add_argument("--code", help="pair: one-time pairing code shown by the Studio")
    return ap


OPS = {"columns": "jde_table_columns", "query": "jde_query", "count": "jde_count", "dd_item": "jde_dd_item",
       "udc": "jde_udc", "object": "jde_object", "project": "jde_project", "where_used": "jde_where_used"}


def _op_args(a) -> tuple[str, dict]:
    n = a.names
    need = {"columns": 1, "query": 1, "count": 1, "udc": 2, "project": 1, "where": 1}
    if a.command in need and len(n) < need[a.command]:
        raise OpError(f"{a.command} needs {need[a.command]} name(s)")
    if a.command in ("dd", "object") and not n:
        raise OpError(f"{a.command} needs at least one name")
    ds = {"datasource": a.datasource} if a.datasource else {}
    cols = [c.strip() for c in a.cols.split(",")] if a.cols else []
    return {
        "columns": lambda: ("columns", {"table": n[0], **ds}),
        "query": lambda: ("query", {"table": n[0], "where": a.where, "cols": cols, "max_rows": a.max, **ds}),
        "count": lambda: ("count", {"table": n[0], "where": a.where, **ds}),
        "dd": lambda: ("dd_item", {"items": n}),
        "udc": lambda: ("udc", {"system_code": n[0], "record_type": n[1],
                                "codes": a.codes.split("|") if a.codes else []}),
        "object": lambda: ("object", {"names": n, "versions": a.versions}),
        "project": lambda: ("project", {"project": n[0]}),
        "where": lambda: ("where_used", {"name": n[0], "kind": a.kind, "uses": a.uses,
                                         "max_items": a.max or 100}),
    }[a.command]()


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_intermixed_args(argv)
    try:
        profile = load_profile(a.profile)
        policy = load_policy(a.policy)
        if a.command == "serve":
            return _serve(profile, policy)
        if a.command == "pair":
            if not a.studio or not a.code:
                raise OpError("pair needs --studio and --code")
            from .link.client import pair
            _print(pair(profile, a.studio, a.code))
            return 0
        if a.command == "connect":
            return _connect(profile, policy)
        if a.command == "ais-login":
            return _ais_login(profile)
        if a.command == "ais-check":
            ctx = Context(profile, policy, "jde_ais_check")
            try:
                result = run_tool(ctx, "jde_ais_check", {})
            finally:
                ctx.close()
            _print(result)
            return 0 if result.get("ok") else 1
        if a.command == "probe":
            checks = static_checks(profile)
            if all(c["ok"] for c in checks):
                backend = open_backend(profile)
                try:
                    checks += kernel_checks(backend, profile)
                finally:
                    backend.close()
            _print(summarize(checks))
            return 0
        op, args = _op_args(a)
        policy.check_datasource(args.get("datasource"))
        ctx = Context(profile, policy, OPS[op])
        try:
            _print(run_tool(ctx, OPS[op], args))
        finally:
            ctx.close()
        return 0
    except (ConfigError, PolicyError, KernelError, OpError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def _server(profile, policy, mode: str, policy_path=None):
    from .jobs import JobManager
    from .mcp.server import Server
    failed = [c for c in static_checks(profile) if not c["ok"]]
    if failed:
        raise ConfigError("; ".join(f"{c['check']}: {c['detail']}" for c in failed))
    audit = Audit(profile.work_dir / "audit.jsonl", profile.name)
    audit.record("start", mode=mode, profile=profile.summary(), policy=policy.summary())
    jobs = JobManager(profile.source, policy.source, profile.work_dir, profile.job_timeout_seconds)
    link = mode == "link"
    return Server(profile, policy, jobs, audit, include_studio=link, max_text=50_000_000 if link else 400_000), audit


def _serve(profile, policy) -> int:
    from .mcp.server import serve
    server, audit = _server(profile, policy, "mcp")
    serve(server)
    audit.record("stop")
    return 0


def _connect(profile, policy) -> int:
    from .link.client import LinkClient, load_credentials
    creds = load_credentials(profile)
    server, audit = _server(profile, policy, "link")
    client = LinkClient(profile, server, audit, creds)
    print(f"linking to {creds['link_url']} as runner {creds['runner_id']} (Ctrl+C to stop)", file=sys.stderr)
    try:
        client.run_forever()
    except KeyboardInterrupt:
        client.stop()
    audit.record("stop")
    return 0


def _ais_login(profile) -> int:
    """Ask for the AIS password and keep it in Windows Credential Manager, bound to the profile's AIS URL and user."""
    import getpass
    from .ais import AisError, AisSettings
    from .ais.credentials import CredentialError, default_store
    try:
        settings = AisSettings.from_profile(profile)
    except AisError as e:
        raise OpError(str(e)) from None
    if not sys.stdin.isatty():
        raise OpError("ais-login asks for the password: run it in a terminal")
    if settings.insecure:
        print(f"warning: {settings.url} is plain http: the password crosses the network unencrypted", file=sys.stderr)
    password = getpass.getpass(f"AIS password for {settings.user} @ {settings.url}: ")
    if not password:
        raise OpError("no password entered; nothing was saved")
    try:
        target = default_store().write(settings.url, settings.user, password)
    except CredentialError as e:
        raise OpError(str(e)) from None
    print(f"saved in Windows Credential Manager as {target}; test it with: python -m jde_runner ais-check "
          "--profile ... --policy ...", file=sys.stderr)
    return 0


def _print(value) -> None:
    sys.stdout.write(json.dumps(value, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    sys.exit(main())
