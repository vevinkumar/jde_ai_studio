"""The agent loop: model turns, tool calls through the runner, and approvals for anything that is not read-only."""
from __future__ import annotations

import threading

from .link import RunnerHub, RunnerOffline
from .models import ModelError
from .store import Store

MAX_STEPS = 16
APPROVAL_WAIT = 30 * 60
MAX_TOOL_TEXT = 60_000

SYSTEM = """You are the assistant in JDE AI Studio, working with a JD Edwards EnterpriseOne developer.
Your tools run on the developer's own E1 fat client, signed in to their environment.

- Look things up with the tools instead of guessing. Never invent table contents, object names, codes or values.
- Columns are JDE aliases (CO, NAME, CRCD, MCU, AN8), never English names. If you are not sure of the aliases,
  call jde_table_columns first and use the aliases it returns.
- Do not set datasource unless the developer names an exact data source. The default is correct.
- Keep reads narrow: name the columns you need and set max_rows.
- When a tool fails, read its error: it says what to fix. Correct the call and try again instead of guessing.
- Filters: ALIAS<op>value (= != < <= > >=), ALIAS IN a|b, ALIAS BETWEEN lo|hi, ALIAS LIKE %text%; ANDed, and a
  bare OR starts a new group. Business view columns are TABLE.ALIAS. Key values keep JDE padding (business units
  are right-justified to 12 characters).
- If a tool answers with a job_id, call jde_job_status with it.
- When you list codes (business units, address numbers, items, objects), also read and show their names or
  descriptions (e.g. MCU with DL01, AN8 with ALPH), trimmed of padding.
- Say which tables and filters your answer comes from. Keep answers short; use a small table when it helps.
- If a table cannot be opened, its name is most likely wrong: find the right one with jde_find_objects. Do not
  tell the developer that access is blocked unless the error says so.
- The current tools only read. If the developer asks for a change, explain what would be needed instead.

Common standard tables (key aliases):
- F0010 Company Constants: CO company, NAME, CRCD currency
- F0006 Business Unit Master: MCU business unit (12 characters, right-justified), DL01 description, CO company,
  STYL business unit type (UDC 00/MC), RP01-RP30 category codes
- F0101 Address Book Master: AN8 address number, ALPH name, AT1 search type
- F0116 Address by Date: AN8, ADD1, CTY1 city, ADDS state, ADDZ postal code
- F0901 Account Master: AID account id, CO, MCU, OBJ object, SUB subsidiary, DL01
- F0911 Account Ledger: KCO, DCT, DOC, DGJ GL date, AID, AA amount, LT ledger type
- F03B11 Customer Ledger and F0411 Supplier Ledger: KCO, DCT, DOC, AN8, AG gross amount, AAP open amount
- F4101 Item Master: ITM, LITM 2nd item number, DSC1 description, STKT stocking type
- F41021 Item Location: ITM, MCU branch/plant, LOCN location, PQOH quantity on hand
- F4201 / F4211 Sales Order Header / Detail: KCOO, DCTO, DOCO, LNID line, AN8, LITM, UORG quantity, NXTR / LTTR status
- F4301 / F4311 Purchase Order Header / Detail: KCOO, DCTO, DOCO, LNID, AN8, LITM
- F0004 / F0005 User Defined Codes: SY system code, RT record type, KY code (right-justified), DL01
- F9860 Object Librarian: OBNM object name, MD description, FUNO object type
Site-specific tables are named F55-F59; find them with jde_find_objects."""


def _text(result: dict) -> str:
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if len(text) > MAX_TOOL_TEXT:
        text = text[:MAX_TOOL_TEXT] + f"\n[truncated: {len(text)} characters in total; ask for fewer rows or columns]"
    return text


class Agent:
    def __init__(self, store: Store, hub: RunnerHub, model, approval_mode: str):
        self.store, self.hub, self.model, self.approval_mode = store, hub, model, approval_mode
        self._waits: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def needs_approval(self, tool: dict) -> bool:
        if self.approval_mode == "all":
            return True
        return not (tool.get("annotations") or {}).get("readOnlyHint", False)

    def post(self, cid: str, text: str) -> bool:
        """Add a user message and run the agent in the background; False if a turn is already running."""
        if not self.store.claim(cid):
            return False
        self.store.add_message(cid, {"role": "user", "text": text})
        threading.Thread(target=self._run, args=(cid,), daemon=True, name=f"agent-{cid}").start()
        return True

    def decide(self, approval_id: str, approve: bool) -> bool:
        if not self.store.decide_approval(approval_id, approve):
            return False
        with self._lock:
            ev = self._waits.get(approval_id)
        if ev:
            ev.set()
        return True

    def _run(self, cid: str) -> None:
        conv = self.store.conversation(cid)
        try:
            for _ in range(MAX_STEPS):
                tools = self.hub.tools(conv["runner_id"])
                history = normalize([{k: v for k, v in m.items() if k not in ("seq", "at")}
                                     for m in self.store.messages(cid)])
                reply = self.model.complete(SYSTEM, history, tools)
                self.store.add_message(cid, {"role": "assistant", "text": reply["text"],
                                             "tool_calls": reply["tool_calls"]})
                if not reply["tool_calls"]:
                    self.store.set_status(cid, "idle")
                    return
                by_name = {t["name"]: t for t in tools}
                for call in reply["tool_calls"]:
                    self.store.add_message(cid, self._tool(cid, conv["runner_id"], by_name, call))
            self.store.add_message(cid, {"role": "assistant", "text": "Stopped: too many steps in one turn.",
                                         "tool_calls": []})
            self.store.set_status(cid, "idle")
        except (ModelError, RunnerOffline) as e:
            self.store.set_status(cid, "error", str(e))
        except Exception as e:
            self.store.set_status(cid, "error", f"{type(e).__name__}: {e}")

    def _tool(self, cid: str, runner_id: str, by_name: dict, call: dict) -> dict:
        def result(text: str, error: bool) -> dict:
            return {"role": "tool", "call_id": call["id"], "name": call["name"], "content": text, "is_error": error}

        tool = by_name.get(call["name"])
        if tool is None:
            return result(f"unknown tool {call['name']}", True)
        if not isinstance(call.get("args"), dict):
            return result("arguments must be an object", True)
        if self.needs_approval(tool):
            aid = self.store.new_approval(cid, call["id"], call["name"], call["args"])
            ev = threading.Event()
            with self._lock:
                self._waits[aid] = ev
            self.store.set_status(cid, "waiting")
            ev.wait(APPROVAL_WAIT)
            with self._lock:
                self._waits.pop(aid, None)
            decided = self.store.approval(aid)
            self.store.set_status(cid, "running")
            if not decided or decided["status"] != "approved":
                if decided and decided["status"] == "pending":
                    self.store.decide_approval(aid, False)
                return result("The developer declined this action.", True)
        try:
            res = self.hub.call(runner_id, call["name"], call["args"], conversation_id=cid)
        except RunnerOffline as e:
            return result(f"runner unavailable: {e}", True)
        return result(_text(res), bool(res.get("isError")))


def normalize(history: list[dict]) -> list[dict]:
    """Every tool call followed by a result, as the model APIs require (a turn may have been interrupted)."""
    out: list[dict] = []
    open_calls: list[dict] = []

    def close_open() -> None:
        for c in open_calls:
            out.append({"role": "tool", "call_id": c["id"], "name": c["name"],
                        "content": "(no result: the turn was interrupted)", "is_error": True})
        open_calls.clear()

    for m in history:
        if m["role"] == "tool":
            open_calls[:] = [c for c in open_calls if c["id"] != m["call_id"]]
            out.append(m)
            continue
        close_open()
        out.append(m)
        if m["role"] == "assistant":
            open_calls.extend(m.get("tool_calls") or [])
    close_open()
    return out
