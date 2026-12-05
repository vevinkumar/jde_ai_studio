"""Wire protocol shared by the runner and the Studio: a minimal WebSocket (RFC 6455) and signed messages.

Keep this file identical in both packages (jde_runner/link/wire.py and jde_studio/wire.py).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import struct
import threading
import time
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 32 * 1024 * 1024
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
CLOCK_SKEW = 60


class WireError(Exception):
    """Protocol violation, closed connection or failed verification."""


# -- WebSocket ---------------------------------------------------------------------------------------------------
def _xor(data: bytes, key: bytes) -> bytes:
    if not data:
        return data
    n = len(data)
    pad = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")


class WebSocket:
    """Text-message WebSocket over a connected socket. Clients mask frames; servers do not."""

    def __init__(self, sock: socket.socket, reader, mask: bool):
        self.sock, self.reader, self.mask = sock, reader, mask
        self._send_lock = threading.Lock()
        self.closed = False

    def _read(self, n: int) -> bytes:
        data = self.reader.read(n)
        if data is None or len(data) < n:
            raise WireError("connection closed")
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        head = bytearray([0x80 | opcode])
        mask_bit = 0x80 if self.mask else 0
        n = len(payload)
        if n < 126:
            head.append(mask_bit | n)
        elif n < 1 << 16:
            head.append(mask_bit | 126)
            head += struct.pack(">H", n)
        else:
            head.append(mask_bit | 127)
            head += struct.pack(">Q", n)
        if self.mask:
            key = os.urandom(4)
            head += key
            payload = _xor(payload, key)
        with self._send_lock:
            self.sock.sendall(bytes(head) + payload)

    def send(self, text: str) -> None:
        if self.closed:
            raise WireError("connection closed")
        try:
            self._send_frame(OP_TEXT, text.encode("utf-8"))
        except OSError as e:
            self.closed = True
            raise WireError(f"send failed: {e}") from None

    def recv(self) -> str:
        """Next text message; raises WireError when the connection ends."""
        parts: list[bytes] = []
        size = 0
        try:
            while True:
                b1, b2 = self._read(2)
                fin, opcode = b1 & 0x80, b1 & 0x0F
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                key = self._read(4) if b2 & 0x80 else None
                if n > MAX_MESSAGE:
                    raise WireError("message too large")
                payload = self._read(n) if n else b""
                if key:
                    payload = _xor(payload, key)
                if opcode == OP_PING:
                    self._send_frame(OP_PONG, payload)
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    self.closed = True
                    try:
                        self._send_frame(OP_CLOSE, payload[:2])
                    except OSError:
                        pass
                    raise WireError("closed by peer")
                if opcode not in (OP_TEXT, OP_CONT, OP_BIN):
                    raise WireError(f"unsupported opcode {opcode}")
                size += len(payload)
                if size > MAX_MESSAGE:
                    raise WireError("message too large")
                parts.append(payload)
                if fin:
                    return b"".join(parts).decode("utf-8")
        except OSError as e:
            self.closed = True
            raise WireError(f"receive failed: {e}") from None
        except WireError:
            self.closed = True
            raise

    def ping(self) -> None:
        self._send_frame(OP_PING, b"")

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self._send_frame(OP_CLOSE, struct.pack(">H", 1000))
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def connect(url: str, timeout: float = 15.0, cafile: str | None = None) -> WebSocket:
    """Open a client WebSocket to ws:// or wss:// url."""
    u = urlsplit(url)
    if u.scheme not in ("ws", "wss"):
        raise WireError(f"not a WebSocket URL: {url}")
    port = u.port or (443 if u.scheme == "wss" else 80)
    sock = socket.create_connection((u.hostname, port), timeout=timeout)
    if u.scheme == "wss":
        ctx = ssl.create_default_context(cafile=cafile)
        sock = ctx.wrap_socket(sock, server_hostname=u.hostname)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    request = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
    sock.sendall(request.encode("ascii"))
    reader = sock.makefile("rb")
    status = reader.readline().decode("latin-1")
    headers = {}
    while True:
        line = reader.readline().decode("latin-1").strip()
        if not line:
            break
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    if " 101 " not in status + " " or headers.get("sec-websocket-accept") != accept_key(key):
        sock.close()
        raise WireError(f"WebSocket handshake refused: {status.strip()}")
    sock.settimeout(None)
    return WebSocket(sock, reader, mask=True)


# -- signing -----------------------------------------------------------------------------------------------------
def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(secret: str, obj) -> str:
    return hmac.new(bytes.fromhex(secret), canonical(obj), hashlib.sha256).hexdigest()


def verify(secret: str, obj, signature: str) -> bool:
    return isinstance(signature, str) and hmac.compare_digest(sign(secret, obj), signature)


def new_secret() -> str:
    return os.urandom(32).hex()


def new_nonce() -> str:
    return os.urandom(16).hex()


class NonceCache:
    """Remembers nonces until they expire, to refuse replays."""

    def __init__(self):
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def use(self, nonce: str, expires_at: float) -> bool:
        now = time.time()
        with self._lock:
            for k in [k for k, t in self._seen.items() if t < now]:
                del self._seen[k]
            if nonce in self._seen:
                return False
            self._seen[nonce] = expires_at + CLOCK_SKEW
            return True


def make_command(secret: str, runner_id: str, tool: str, args: dict, ttl: float = 120.0, cmd_id: str | None = None) -> dict:
    now = time.time()
    cmd = {"id": cmd_id or new_nonce(), "runner_id": runner_id, "tool": tool, "args": args,
           "issued_at": round(now, 3), "expires_at": round(now + ttl, 3), "nonce": new_nonce()}
    return {"type": "command", "cmd": cmd, "sig": sign(secret, cmd)}


def check_command(secret: str, runner_id: str, message: dict, nonces: NonceCache) -> dict:
    """The verified command, or WireError saying why it is refused."""
    cmd, sig = message.get("cmd"), message.get("sig")
    if not isinstance(cmd, dict) or not verify(secret, cmd, sig):
        raise WireError("bad signature")
    if cmd.get("runner_id") != runner_id:
        raise WireError("command is for another runner")
    now = time.time()
    if not isinstance(cmd.get("expires_at"), (int, float)) or cmd["expires_at"] < now:
        raise WireError("command expired")
    if not isinstance(cmd.get("issued_at"), (int, float)) or cmd["issued_at"] > now + CLOCK_SKEW:
        raise WireError("command issued in the future")
    if not isinstance(cmd.get("nonce"), str) or not nonces.use(cmd["nonce"], cmd["expires_at"]):
        raise WireError("command replayed")
    if not isinstance(cmd.get("tool"), str) or not isinstance(cmd.get("args"), dict):
        raise WireError("malformed command")
    return cmd


def make_signed(secret: str, kind: str, body: dict) -> dict:
    return {"type": kind, "body": body, "sig": sign(secret, {"type": kind, "body": body})}


def check_signed(secret: str, message: dict) -> dict:
    body = message.get("body")
    if not isinstance(body, dict) or not verify(secret, {"type": message.get("type"), "body": body},
                                                message.get("sig")):
        raise WireError("bad signature")
    return body
