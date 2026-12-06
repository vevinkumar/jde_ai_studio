"""Cards: questions the Studio puts to the developer, and the answers they can give.

  approval  a tool call that changes something        approve / decline      -> approved / denied
  scope     OMW project(s) and object names to work in  confirm / decline      -> confirmed / declined
  action    a step only the developer can do            done / failed          -> done / failed
  review    a generated artifact, before it is installed accept / reject       -> accepted / rejected

Approval, scope and action cards hold the agent's turn until they are answered (or expire). Review cards do not:
the agent goes on, and the answer is checked when the artifact is installed.
"""
from __future__ import annotations

import threading

KINDS = ("approval", "scope", "action", "review")
PREFIX = {"approval": "apr", "scope": "scp", "action": "act", "review": "rev"}
ANSWERS = {
    "approval": {"approve": "approved", "decline": "denied"},
    "scope": {"confirm": "confirmed", "decline": "declined"},
    "action": {"done": "done", "failed": "failed"},
    "review": {"accept": "accepted", "reject": "rejected"},
}
BLOCKING = ("approval", "scope", "action")
ID_PATTERN = r"(?:apr|scp|act|rev)_[0-9a-f]{12}"
MAX_NOTE = 2000


def status_for(kind: str, answer: str) -> str | None:
    return ANSWERS.get(kind, {}).get(answer)


class CardWaiter:
    """Wakes the agent thread that waits for a card when the developer answers it."""

    def __init__(self):
        self._events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def register(self, card_id: str) -> threading.Event:
        ev = threading.Event()
        with self._lock:
            self._events[card_id] = ev
        return ev

    def release(self, card_id: str) -> None:
        with self._lock:
            self._events.pop(card_id, None)

    def wake(self, card_id: str) -> None:
        with self._lock:
            ev = self._events.get(card_id)
        if ev:
            ev.set()
