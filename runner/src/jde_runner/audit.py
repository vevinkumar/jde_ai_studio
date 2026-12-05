"""Append-only audit log of every tool call (JSON lines)."""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path


class Audit:
    def __init__(self, path: Path, instance: str):
        self.path = path
        self.instance = instance
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **fields) -> None:
        rec = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "instance": self.instance, "event": event, **fields}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
