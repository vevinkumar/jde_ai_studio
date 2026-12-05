"""Runner connections: authenticate a runner's hello, send it signed commands, collect signed results."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

from . import wire
from .store import Store


class RunnerOffline(Exception):
    pass


@dataclass
class Connection:
    runner_id: str
    ws: wire.WebSocket
    secret: str
    instance: str
    version: str
    tools: list[dict]
    connected_at: float = field(default_factory=time.time)
    pending: dict = field(default_factory=dict)          # command id -> [Event, result]
    lock: threading.Lock = field(default_factory=threading.Lock)


class RunnerHub:
    def __init__(self, store: Store, command_ttl: float = 120.0):
        self.store = store
        self.ttl = command_ttl
        self._conns: dict[str, Connection] = {}
        self._lock = threading.Lock()

    # -- connections -------------------------------------------------------------------------------------------
    def handle(self, ws: wire.WebSocket) -> None:
        """Serve one runner connection until it closes (called on the HTTP server's thread)."""
        try:
            hello = json.loads(ws.recv())
            runner_id = (hello.get("body") or {}).get("runner_id")
            secret = self.store.runner_secret(runner_id) if isinstance(runner_id, str) else None
            if hello.get("type") != "hello" or not secret:
                raise wire.WireError("unknown runner")
            body = wire.check_signed(secret, hello)
            if abs(time.time() - float(body.get("ts", 0))) > wire.CLOCK_SKEW:
                raise wire.WireError("hello is too old; check the clocks")
            tools = body.get("tools") if isinstance(body.get("tools"), list) else []
            conn = Connection(runner_id, ws, secret, str(body.get("instance", "")), str(body.get("version", "")),
                              tools)
            ws.send(json.dumps(wire.make_signed(secret, "welcome", {"runner_id": runner_id, "ts": time.time()})))
        except (wire.WireError, ValueError, TypeError):
            ws.close()
            return
        with self._lock:
            old = self._conns.get(runner_id)
            self._conns[runner_id] = conn
        if old:
            old.ws.close()
        self.store.touch_runner(runner_id)
        try:
            while True:
                message = json.loads(ws.recv())
                if message.get("type") != "result":
                    continue
                try:
                    body = wire.check_signed(secret, message)
                except wire.WireError:
                    continue
                with conn.lock:
                    slot = conn.pending.get(body.get("id"))
                if slot:
                    slot[1] = body.get("result")
                    slot[0].set()
        except (wire.WireError, ValueError):
            pass
        finally:
            with self._lock:
                if self._conns.get(runner_id) is conn:
                    del self._conns[runner_id]
            with conn.lock:
                for slot in conn.pending.values():
                    slot[0].set()
            self.store.touch_runner(runner_id)
            ws.close()

    def online(self) -> dict[str, dict]:
        with self._lock:
            return {rid: {"instance": c.instance, "version": c.version, "connected_at": c.connected_at,
                          "tools": len(c.tools)} for rid, c in self._conns.items()}

    def tools(self, runner_id: str) -> list[dict]:
        with self._lock:
            conn = self._conns.get(runner_id)
        if not conn:
            raise RunnerOffline(f"runner {runner_id} is not connected")
        return conn.tools

    # -- commands ----------------------------------------------------------------------------------------------
    def call(self, runner_id: str, tool: str, args: dict, timeout: float = 300.0,
             conversation_id: str | None = None) -> dict:
        """Send one signed command and wait for the runner's result (an MCP tool result)."""
        with self._lock:
            conn = self._conns.get(runner_id)
        if not conn:
            raise RunnerOffline(f"runner {runner_id} is not connected")
        message = wire.make_command(conn.secret, runner_id, tool, args, ttl=self.ttl)
        cmd_id = message["cmd"]["id"]
        slot = [threading.Event(), None]
        with conn.lock:
            conn.pending[cmd_id] = slot
        self.store.log_command(cmd_id, runner_id, conversation_id, tool, args)
        try:
            conn.ws.send(json.dumps(message))
            if not slot[0].wait(timeout) or slot[1] is None:
                self.store.finish_command(cmd_id, "lost", None)
                raise RunnerOffline(f"no result from runner {runner_id} for {tool}")
            result = slot[1]
            self.store.finish_command(cmd_id, "error" if result.get("isError") else "done", result)
            return result
        except wire.WireError as e:
            self.store.finish_command(cmd_id, "lost", None)
            raise RunnerOffline(str(e)) from None
        finally:
            with conn.lock:
                conn.pending.pop(cmd_id, None)
