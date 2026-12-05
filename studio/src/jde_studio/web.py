"""HTTP server: the chat page, a small JSON API, pairing, and the runner WebSocket endpoint (/link)."""
from __future__ import annotations

import hmac
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import urlsplit

from . import __version__, wire
from .agent import Agent
from .config import Settings
from .link import RunnerHub
from .store import Store

MAX_BODY = 1 << 20


class App:
    def __init__(self, settings: Settings, store: Store, hub: RunnerHub, agent: Agent, token: str):
        self.settings, self.store, self.hub, self.agent, self.token = settings, store, hub, agent, token

    def link_url(self, host_header: str | None, forwarded_proto: str | None = None) -> str:
        """The address runners connect to. Behind an https proxy or tunnel (X-Forwarded-Proto: https) it is wss."""
        if self.settings.public_url:
            u = urlsplit(self.settings.public_url)
            scheme = "wss" if u.scheme == "https" else "ws"
            return f"{scheme}://{u.netloc}{u.path.rstrip('/')}/link"
        scheme = "wss" if (forwarded_proto or "").split(",")[0].strip().lower() == "https" else "ws"
        return f"{scheme}://{host_header or f'{self.settings.host}:{self.settings.port}'}/link"

    def state(self) -> dict:
        online = self.hub.online()
        runners = [dict(r, online=r["id"] in online, **online.get(r["id"], {})) for r in self.store.runners()]
        return {"version": __version__, "model": self.settings.model.summary(), "approval": self.settings.approval,
                "runners": runners, "conversations": self.store.conversations()}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "jde-studio"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # keep stdout quiet; the store keeps the record
            pass

        # -- helpers --------------------------------------------------------------------------------------------
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("request too large")
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def _authorized(self) -> bool:
            auth = self.headers.get("Authorization", "")
            return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:], app.token)

        # -- routes ---------------------------------------------------------------------------------------------
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/link":
                return self._link()
            if path in ("/", "/index.html"):
                page = resources.files("jde_studio").joinpath("static/index.html").read_bytes()
                return self._send(200, page, "text/html; charset=utf-8")
            if not self._authorized():
                return self._json(401, {"error": "missing or wrong access token"})
            if path == "/api/state":
                return self._json(200, app.state())
            m = re.fullmatch(r"/api/conversations/(cnv_[0-9a-f]{12})", path)
            if m:
                conv = app.store.conversation(m.group(1))
                if not conv:
                    return self._json(404, {"error": "no such conversation"})
                return self._json(200, {"conversation": conv, "messages": app.store.messages(conv["id"]),
                                        "approvals": app.store.approvals(conv["id"])})
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            path = urlsplit(self.path).path
            try:
                body = self._body()
            except (ValueError, json.JSONDecodeError) as e:
                return self._json(400, {"error": str(e)})
            if path == "/api/pair":
                return self._pair(body)
            if not self._authorized():
                return self._json(401, {"error": "missing or wrong access token"})
            if path == "/api/pairing-codes":
                return self._json(201, app.store.new_pairing_code())
            if path == "/api/conversations":
                rid = body.get("runner_id")
                if not isinstance(rid, str) or not app.store.runner_secret(rid):
                    return self._json(400, {"error": "choose a paired runner"})
                title = str(body.get("title") or "New conversation")
                return self._json(201, {"id": app.store.new_conversation(rid, title)})
            m = re.fullmatch(r"/api/conversations/(cnv_[0-9a-f]{12})/messages", path)
            if m:
                text = body.get("text")
                if not isinstance(text, str) or not text.strip() or len(text) > 20000:
                    return self._json(400, {"error": "text is required (at most 20000 characters)"})
                if not app.store.conversation(m.group(1)):
                    return self._json(404, {"error": "no such conversation"})
                if not app.agent.post(m.group(1), text.strip()):
                    return self._json(409, {"error": "the assistant is still working on the last message"})
                return self._json(202, {"ok": True})
            m = re.fullmatch(r"/api/approvals/(apr_[0-9a-f]{12})", path)
            if m:
                if not isinstance(body.get("approve"), bool):
                    return self._json(400, {"error": "approve must be true or false"})
                if not app.agent.decide(m.group(1), body["approve"]):
                    return self._json(409, {"error": "this approval was already decided"})
                return self._json(200, {"ok": True})
            return self._json(404, {"error": "not found"})

        def _pair(self, body: dict):
            code, name = body.get("code"), body.get("name")
            if not isinstance(code, str) or not isinstance(name, str) or not name.strip():
                return self._json(400, {"error": "code and name are required"})
            if not app.store.redeem_code(code):
                return self._json(403, {"error": "the pairing code is wrong, used or expired"})
            secret = wire.new_secret()
            rid = app.store.add_runner(name.strip(), str(body.get("version", "")), secret)
            return self._json(201, {"runner_id": rid, "secret": secret,
                                    "link_url": app.link_url(self.headers.get("Host"),
                                                             self.headers.get("X-Forwarded-Proto"))})

        def _link(self):
            key = self.headers.get("Sec-WebSocket-Key")
            if self.headers.get("Upgrade", "").lower() != "websocket" or not key:
                return self._json(400, {"error": "WebSocket upgrade expected"})
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", wire.accept_key(key))
            self.end_headers()
            self.wfile.flush()
            self.close_connection = True
            app.hub.handle(wire.WebSocket(self.connection, self.rfile, mask=False))

    return Handler


def load_token(settings: Settings) -> str:
    path = settings.data_dir / "access_token"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    return token


def build(settings: Settings, model=None) -> tuple[ThreadingHTTPServer, App]:
    from .models import make_model
    store = Store(settings.data_dir / "studio.db")
    store.reset_interrupted()
    hub = RunnerHub(store)
    agent = Agent(store, hub, model or make_model(settings.model), settings.approval)
    app = App(settings, store, hub, agent, load_token(settings))
    server = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    server.daemon_threads = True
    return server, app
