"""Pairing with a Studio, and the outbound link that carries signed commands to this runner.

The runner opens the connection; it never listens. Every command must carry a valid signature for this runner,
be unexpired and unused, and then passes the same argument and policy checks as an MCP call.
"""
from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .. import __version__
from ..audit import Audit
from ..config import ConfigError, Profile
from ..mcp.tools import public_list
from . import wire

CREDENTIALS = "link.json"


def credentials_path(profile: Profile) -> Path:
    return profile.work_dir / CREDENTIALS


def pair(profile: Profile, studio_url: str, code: str) -> dict:
    """Exchange a one-time pairing code for this runner's id and secret; stores them in the work folder."""
    body = json.dumps({"code": code.strip(), "name": profile.name, "version": __version__}).encode("utf-8")
    req = urllib.request.Request(studio_url.rstrip("/") + "/api/pair", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            answer = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ConfigError(f"pairing refused: {e.read().decode('utf-8', 'replace')[:300]}") from None
    except (urllib.error.URLError, OSError) as e:
        raise ConfigError(f"cannot reach the Studio at {studio_url}: {e}") from None
    creds = {"studio_url": studio_url.rstrip("/"), "link_url": answer["link_url"], "runner_id": answer["runner_id"],
             "secret": answer["secret"]}
    path = credentials_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(creds, indent=1), encoding="utf-8")
    return {"runner_id": creds["runner_id"], "link_url": creds["link_url"], "credentials": str(path)}


def load_credentials(profile: Profile) -> dict:
    path = credentials_path(profile)
    try:
        creds = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"this runner is not paired yet (no {path}); run the pair command first") from None
    for key in ("link_url", "runner_id", "secret"):
        if not creds.get(key):
            raise ConfigError(f"{path} has no {key}; pair again")
    return creds


class LinkClient:
    def __init__(self, profile: Profile, server, audit: Audit, creds: dict):
        self.profile, self.server, self.audit = profile, server, audit
        self.url, self.runner_id, self.secret = creds["link_url"], creds["runner_id"], creds["secret"]
        self.nonces = wire.NonceCache()
        self.stopping = threading.Event()
        self.ws: wire.WebSocket | None = None

    def run_forever(self, max_backoff: float = 60.0) -> None:
        delay = 2.0
        while not self.stopping.is_set():
            try:
                self.run_once()
                delay = 2.0
            except (wire.WireError, OSError) as e:
                self.audit.record("link_down", reason=str(e))
            if self.stopping.wait(delay + random.random()):
                break
            delay = min(delay * 2, max_backoff)

    def stop(self) -> None:
        self.stopping.set()
        if self.ws:
            self.ws.close()

    def run_once(self) -> None:
        ws = wire.connect(self.url)
        self.ws = ws
        try:
            hello = {"runner_id": self.runner_id, "ts": time.time(), "nonce": wire.new_nonce(),
                     "instance": self.profile.name, "version": __version__, "tools": public_list()}
            ws.send(json.dumps(wire.make_signed(self.secret, "hello", hello)))
            welcome = json.loads(ws.recv())
            body = wire.check_signed(self.secret, welcome)
            if welcome.get("type") != "welcome" or body.get("runner_id") != self.runner_id:
                raise wire.WireError("the Studio did not accept this runner")
            self.audit.record("link_up", studio=self.url)
            while not self.stopping.is_set():
                message = json.loads(ws.recv())
                if message.get("type") == "command":
                    threading.Thread(target=self._handle, args=(ws, message), daemon=True).start()
        finally:
            ws.close()
            self.ws = None

    def _handle(self, ws: wire.WebSocket, message: dict) -> None:
        cmd_id = (message.get("cmd") or {}).get("id")
        try:
            cmd = wire.check_command(self.secret, self.runner_id, message, self.nonces)
        except wire.WireError as e:
            self.audit.record("link_refused", command=cmd_id, reason=str(e))
            result = {"content": [{"type": "text", "text": f"refused by the runner: {e}"}], "isError": True}
        else:
            self.audit.record("link_command", command=cmd["id"], tool=cmd["tool"])
            result = self.server.call(cmd["tool"], cmd["args"])
        try:
            ws.send(json.dumps(wire.make_signed(self.secret, "result", {"id": cmd_id, "result": result})))
        except wire.WireError as e:
            self.audit.record("link_send_failed", command=cmd_id, reason=str(e))
