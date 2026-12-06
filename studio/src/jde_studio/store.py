"""Studio data: paired runners, pairing codes, conversations, cards, artifacts and the command log (SQLite)."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import cards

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
CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, conversation_id TEXT, kind TEXT, call_id TEXT, tool TEXT,
    artifact_id TEXT, payload TEXT, status TEXT, note TEXT, created_at REAL, decided_at REAL);
CREATE INDEX IF NOT EXISTS cards_conversation ON cards (conversation_id);
CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, conversation_id TEXT, runner_id TEXT, kind TEXT,
    object TEXT, omw_type TEXT, sha256 TEXT, size INTEGER, data BLOB, files TEXT, summary TEXT, warnings TEXT,
    validation TEXT, review TEXT, needs_build INTEGER, definition TEXT, status TEXT, install TEXT,
    created_at REAL, updated_at REAL);
CREATE INDEX IF NOT EXISTS artifacts_conversation ON artifacts (conversation_id);
CREATE TABLE IF NOT EXISTS artifact_files (artifact_id TEXT, name TEXT, data BLOB, PRIMARY KEY (artifact_id, name));
CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, runner_id TEXT, conversation_id TEXT, tool TEXT,
    args TEXT, status TEXT, result TEXT, sent_at REAL, finished_at REAL);
"""


def _now() -> float:
    return round(time.time(), 3)


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _approval_view(card: dict) -> dict:
    """An approval card in the shape of the earlier approvals list."""
    return {"id": card["id"], "conversation_id": card["conversation_id"], "call_id": card["call_id"],
            "tool": card["tool"], "args": card["payload"].get("args", {}), "status": card["status"],
            "created_at": card["created_at"], "decided_at": card["decided_at"]}


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._migrate_approvals()
            self._db.commit()

    def _migrate_approvals(self) -> None:
        """Databases of earlier versions keep approvals in their own table; move them into cards."""
        exists = self._db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'approvals'")
        if not exists.fetchone():
            return
        for r in self._db.execute("SELECT * FROM approvals").fetchall():
            payload = {"tool": r["tool"], "args": json.loads(r["args"] or "{}")}
            self._db.execute("INSERT OR IGNORE INTO cards (id, conversation_id, kind, call_id, tool, payload, status, "
                             "created_at, decided_at) VALUES (?, ?, 'approval', ?, ?, ?, ?, ?, ?)",
                             (r["id"], r["conversation_id"], r["call_id"], r["tool"], json.dumps(payload),
                              r["status"], r["created_at"], r["decided_at"]))
        self._db.execute("DROP TABLE approvals")

    def close(self) -> None:
        with self._lock:
            self._db.close()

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
            blocking = ", ".join(f"'{k}'" for k in cards.BLOCKING)
            self._db.execute(f"UPDATE cards SET status = 'expired', decided_at = ? WHERE status = 'pending' "
                             f"AND kind IN ({blocking})", (_now(),))
            self._db.commit()
            return cur.rowcount

    def add_message(self, cid: str, message: dict) -> None:
        self._exec("INSERT INTO messages (conversation_id, data, created_at) VALUES (?, ?, ?)",
                   (cid, json.dumps(message, ensure_ascii=False), _now()))

    def messages(self, cid: str) -> list[dict]:
        return [dict(json.loads(r["data"]), seq=r["seq"], at=r["created_at"])
                for r in self._exec("SELECT seq, data, created_at FROM messages WHERE conversation_id = ? "
                                    "ORDER BY seq", (cid,))]

    # -- cards -------------------------------------------------------------------------------------------------
    def new_card(self, cid: str, kind: str, payload: dict, call_id: str | None = None, tool: str | None = None,
                 artifact_id: str | None = None) -> str:
        if kind not in cards.KINDS:
            raise ValueError(f"unknown card kind {kind}")
        card_id = f"{cards.PREFIX[kind]}_" + uuid.uuid4().hex[:12]
        self._exec("INSERT INTO cards (id, conversation_id, kind, call_id, tool, artifact_id, payload, status, "
                   "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                   (card_id, cid, kind, call_id, tool, artifact_id, json.dumps(payload, ensure_ascii=False), _now()))
        return card_id

    def answer_card(self, card_id: str, answer: str, note: str = "") -> dict | None:
        """Record the developer's answer to a pending card; None if it is unknown, decided or the answer does not
        fit its kind."""
        card = self.card(card_id)
        status = cards.status_for(card["kind"], answer) if card else None
        if not status:
            return None
        with self._lock:
            cur = self._db.execute("UPDATE cards SET status = ?, note = ?, decided_at = ? WHERE id = ? AND "
                                   "status = 'pending'", (status, (note or "")[:cards.MAX_NOTE], _now(), card_id))
            self._db.commit()
            if cur.rowcount != 1:
                return None
        return self.card(card_id)

    def expire_card(self, card_id: str) -> None:
        self._exec("UPDATE cards SET status = 'expired', decided_at = ? WHERE id = ? AND status = 'pending'",
                   (_now(), card_id))

    @staticmethod
    def _card_row(r: sqlite3.Row) -> dict:
        return dict(r, payload=json.loads(r["payload"] or "{}"))

    def card(self, card_id: str) -> dict | None:
        rows = self._exec("SELECT * FROM cards WHERE id = ?", (card_id,))
        return self._card_row(rows[0]) if rows else None

    def cards(self, cid: str) -> list[dict]:
        return [self._card_row(r) for r in
                self._exec("SELECT * FROM cards WHERE conversation_id = ? ORDER BY created_at, rowid", (cid,))]

    def artifact_cards(self, artifact_id: str, kind: str = "review") -> list[dict]:
        return [self._card_row(r) for r in
                self._exec("SELECT * FROM cards WHERE artifact_id = ? AND kind = ? ORDER BY created_at, rowid",
                           (artifact_id, kind))]

    # Approvals are cards of kind "approval"; these keep the earlier interface.
    def new_approval(self, cid: str, call_id: str, tool: str, args: dict, extra: dict | None = None) -> str:
        return self.new_card(cid, "approval", dict(extra or {}, tool=tool, args=args), call_id=call_id, tool=tool,
                             artifact_id=(extra or {}).get("artifact", {}).get("id"))

    def decide_approval(self, aid: str, approve: bool) -> dict | None:
        card = self.card(aid)
        if not card or card["kind"] != "approval":
            return None
        return self.answer_card(aid, "approve" if approve else "decline")

    def approval(self, aid: str) -> dict | None:
        card = self.card(aid)
        return _approval_view(card) if card and card["kind"] == "approval" else None

    def approvals(self, cid: str) -> list[dict]:
        return [_approval_view(c) for c in self.cards(cid) if c["kind"] == "approval"]

    # -- artifacts ---------------------------------------------------------------------------------------------
    def add_artifact(self, cid: str, runner_id: str, kind: str, obj: str, omw_type: str, data: bytes,
                     files: dict | None = None, summary: list | None = None, warnings: list | None = None,
                     validation: dict | None = None, review: dict | None = None, needs_build: bool = False,
                     definition: dict | None = None) -> str:
        art_id = "art_" + uuid.uuid4().hex[:12]
        files = files or {}
        file_index = [{"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                      for n, b in sorted(files.items())]
        with self._lock:
            self._db.execute(
                "INSERT INTO artifacts (id, conversation_id, runner_id, kind, object, omw_type, sha256, size, "
                "data, files, summary, warnings, validation, review, needs_build, definition, status, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'built', ?, ?)",
                (art_id, cid, runner_id, kind, obj, omw_type, hashlib.sha256(data).hexdigest(), len(data),
                 sqlite3.Binary(data), json.dumps(file_index), _dumps(summary or []), _dumps(warnings or []),
                 _dumps(validation or {}), _dumps(review or {}), int(bool(needs_build)), _dumps(definition or {}),
                 _now(), _now()))
            for name, blob in files.items():
                self._db.execute("INSERT INTO artifact_files (artifact_id, name, data) VALUES (?, ?, ?)",
                                 (art_id, name, sqlite3.Binary(blob)))
            self._db.commit()
        return art_id

    @staticmethod
    def _artifact_row(r: sqlite3.Row) -> dict:
        d = {k: r[k] for k in r.keys() if k != "data"}
        for key in ("files", "summary", "warnings", "validation", "review", "definition", "install"):
            d[key] = json.loads(d.get(key) or ("[]" if key in ("files", "summary", "warnings") else "{}"))
        d["needs_build"] = bool(d["needs_build"])
        return d

    def artifact(self, art_id: str) -> dict | None:
        rows = self._exec("SELECT * FROM artifacts WHERE id = ?", (art_id,))
        return self._artifact_row(rows[0]) if rows else None

    def artifacts(self, cid: str) -> list[dict]:
        cols = "id, conversation_id, runner_id, kind, object, omw_type, sha256, size, files, summary, warnings, " \
               "validation, needs_build, status, install, created_at, updated_at"
        out = []
        for r in self._exec(f"SELECT {cols} FROM artifacts WHERE conversation_id = ? ORDER BY created_at, rowid",
                            (cid,)):
            d = dict(r)
            for key in ("files", "summary", "warnings", "validation", "install"):
                d[key] = json.loads(d.get(key) or ("[]" if key in ("files", "summary", "warnings") else "{}"))
            d["needs_build"] = bool(d["needs_build"])
            out.append(d)
        return out

    def artifact_data(self, art_id: str) -> bytes | None:
        rows = self._exec("SELECT data FROM artifacts WHERE id = ?", (art_id,))
        return bytes(rows[0]["data"]) if rows else None

    def artifact_files(self, art_id: str) -> dict[str, bytes]:
        return {r["name"]: bytes(r["data"]) for r in
                self._exec("SELECT name, data FROM artifact_files WHERE artifact_id = ? ORDER BY name", (art_id,))}

    def update_artifact(self, art_id: str, **fields) -> None:
        allowed = {"review", "status", "install", "validation"}
        sets, args = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"cannot update artifact field {key}")
            sets.append(f"{key} = ?")
            args.append(_dumps(value) if isinstance(value, (dict, list)) else value)
        if sets:
            self._exec(f"UPDATE artifacts SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                       (*args, _now(), art_id))

    # -- command log -------------------------------------------------------------------------------------------
    def log_command(self, cmd_id: str, runner_id: str, cid: str | None, tool: str, args: dict) -> None:
        self._exec("INSERT INTO commands (id, runner_id, conversation_id, tool, args, status, sent_at) "
                   "VALUES (?, ?, ?, ?, ?, 'sent', ?)", (cmd_id, runner_id, cid, tool, json.dumps(args), _now()))

    def finish_command(self, cmd_id: str, status: str, result: dict | None) -> None:
        self._exec("UPDATE commands SET status = ?, result = ?, finished_at = ? WHERE id = ?",
                   (status, json.dumps(result, ensure_ascii=False) if result is not None else None, _now(), cmd_id))
