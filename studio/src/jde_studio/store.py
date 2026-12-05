"""Studio data: paired runners, pairing codes, conversations, approvals and the command log (SQLite)."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_TTL = 15 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS runners (id TEXT PRIMARY KEY, name TEXT, secret TEXT, version TEXT,
    paired_at REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS pairing_codes (code TEXT PRIMARY KEY, expires_at REAL, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, runner_id TEXT, title TEXT, status TEXT,
    error TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT,
    data TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, conversation_id TEXT, call_id TEXT, tool TEXT,
    args TEXT, status TEXT, created_at REAL, decided_at REAL);
CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, runner_id TEXT, conversation_id TEXT, tool TEXT,
    args TEXT, status TEXT, result TEXT, sent_at REAL, finished_at REAL);
"""


def _now() -> float:
    return round(time.time(), 3)


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    def _exec(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._db.execute(sql, args)
            rows = cur.fetchall()
            self._db.commit()
            return rows

    # -- pairing -----------------------------------------------------------------------------------------------
    def new_pairing_code(self) -> dict:
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        code = f"{raw[:4]}-{raw[4:]}"
        expires = _now() + CODE_TTL
        self._exec("INSERT INTO pairing_codes (code, expires_at) VALUES (?, ?)", (code, expires))
        return {"code": code, "expires_at": expires}

    def redeem_code(self, code: str) -> bool:
        code = code.strip().upper()
        with self._lock:
            row = self._db.execute("SELECT expires_at, used FROM pairing_codes WHERE code = ?", (code,)).fetchone()
            if not row or row["used"] or row["expires_at"] < time.time():
                return False
            self._db.execute("UPDATE pairing_codes SET used = 1 WHERE code = ?", (code,))
            self._db.commit()
            return True

    def add_runner(self, name: str, version: str, secret: str) -> str:
        rid = "rnr_" + uuid.uuid4().hex[:12]
        self._exec("INSERT INTO runners (id, name, secret, version, paired_at) VALUES (?, ?, ?, ?, ?)",
                   (rid, name[:80], secret, version[:20], _now()))
        return rid

    def runner_secret(self, runner_id: str) -> str | None:
        rows = self._exec("SELECT secret FROM runners WHERE id = ?", (runner_id,))
        return rows[0]["secret"] if rows else None

    def touch_runner(self, runner_id: str) -> None:
        self._exec("UPDATE runners SET last_seen = ? WHERE id = ?", (_now(), runner_id))

    def runners(self) -> list[dict]:
        return [dict(r) for r in self._exec("SELECT id, name, version, paired_at, last_seen FROM runners "
                                             "ORDER BY paired_at")]

    # -- conversations -----------------------------------------------------------------------------------------
    def new_conversation(self, runner_id: str, title: str) -> str:
        cid = "cnv_" + uuid.uuid4().hex[:12]
        now = _now()
        self._exec("INSERT INTO conversations (id, runner_id, title, status, created_at, updated_at) "
                   "VALUES (?, ?, ?, 'idle', ?, ?)", (cid, runner_id, title[:120], now, now))
        return cid

    def conversation(self, cid: str) -> dict | None:
        rows = self._exec("SELECT * FROM conversations WHERE id = ?", (cid,))
        return dict(rows[0]) if rows else None

    def conversations(self) -> list[dict]:
        return [dict(r) for r in self._exec("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 100")]

    def set_status(self, cid: str, status: str, error: str | None = None) -> None:
        self._exec("UPDATE conversations SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                   (status, error, _now(), cid))

    def claim(self, cid: str) -> bool:
        """Mark a conversation as running unless it already is."""
        with self._lock:
            cur = self._db.execute("UPDATE conversations SET status = 'running', error = NULL, updated_at = ? "
                                   "WHERE id = ? AND status NOT IN ('running', 'waiting')", (_now(), cid))
            self._db.commit()
            return cur.rowcount == 1

    def reset_interrupted(self) -> int:
        """At start-up: turns that were running when the Studio stopped can never finish."""
        with self._lock:
            cur = self._db.execute("UPDATE conversations SET status = 'error', error = 'interrupted: the Studio "
                                   "restarted; send the message again', updated_at = ? "
                                   "WHERE status IN ('running', 'waiting')", (_now(),))
            self._db.execute("UPDATE approvals SET status = 'denied', decided_at = ? WHERE status = 'pending'",
                             (_now(),))
            self._db.commit()
            return cur.rowcount

    def add_message(self, cid: str, message: dict) -> None:
        self._exec("INSERT INTO messages (conversation_id, data, created_at) VALUES (?, ?, ?)",
                   (cid, json.dumps(message, ensure_ascii=False), _now()))

    def messages(self, cid: str) -> list[dict]:
        return [dict(json.loads(r["data"]), seq=r["seq"], at=r["created_at"])
                for r in self._exec("SELECT seq, data, created_at FROM messages WHERE conversation_id = ? "
                                    "ORDER BY seq", (cid,))]

    # -- approvals ---------------------------------------------------------------------------------------------
    def new_approval(self, cid: str, call_id: str, tool: str, args: dict) -> str:
        aid = "apr_" + uuid.uuid4().hex[:12]
        self._exec("INSERT INTO approvals (id, conversation_id, call_id, tool, args, status, created_at) "
                   "VALUES (?, ?, ?, ?, ?, 'pending', ?)", (aid, cid, call_id, tool, json.dumps(args), _now()))
        return aid

    def decide_approval(self, aid: str, approve: bool) -> dict | None:
        with self._lock:
            cur = self._db.execute("UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND "
                                   "status = 'pending'", ("approved" if approve else "denied", _now(), aid))
            self._db.commit()
            if cur.rowcount != 1:
                return None
            row = self._db.execute("SELECT * FROM approvals WHERE id = ?", (aid,)).fetchone()
            return dict(row)

    def approval(self, aid: str) -> dict | None:
        rows = self._exec("SELECT * FROM approvals WHERE id = ?", (aid,))
        return dict(rows[0]) if rows else None

    def approvals(self, cid: str) -> list[dict]:
        return [dict(r, args=json.loads(r["args"])) for r in
                self._exec("SELECT * FROM approvals WHERE conversation_id = ? ORDER BY created_at", (cid,))]

    # -- command log -------------------------------------------------------------------------------------------
    def log_command(self, cmd_id: str, runner_id: str, cid: str | None, tool: str, args: dict) -> None:
        self._exec("INSERT INTO commands (id, runner_id, conversation_id, tool, args, status, sent_at) "
                   "VALUES (?, ?, ?, ?, ?, 'sent', ?)", (cmd_id, runner_id, cid, tool, json.dumps(args), _now()))

    def finish_command(self, cmd_id: str, status: str, result: dict | None) -> None:
        self._exec("UPDATE commands SET status = ?, result = ?, finished_at = ? WHERE id = ?",
                   (status, json.dumps(result, ensure_ascii=False) if result is not None else None, _now(), cmd_id))
