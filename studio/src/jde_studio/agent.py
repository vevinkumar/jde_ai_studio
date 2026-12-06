"""The agent loop: model turns, tool calls through the runner or the Studio's own tools, and cards for the
developer (approvals for anything that is not read-only, scope confirmations, developer actions, reviews)."""
from __future__ import annotations

import json
import threading
from collections import OrderedDict

from . import cards
from .link import RunnerHub, RunnerOffline
from .models import ModelError
from .store import Store
from .tools import RunnerSpecProvider, StudioTool, ToolContext, ToolFailure, check_args
from .tools import available as studio_tools

MAX_STEPS = 24
APPROVAL_WAIT = 30 * 60
MAX_TOOL_TEXT = 60_000
MAX_SPEC_CACHES = 50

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
- If jde_confirm_scope and jde_install are not among your tools, the runner's policy is read-only: when the
  developer asks for a change, explain what would be needed instead.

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
Site-specific tables are named F55-F59; find them with jde_find_objects.

Development workflow (new or changed objects, versions, orchestrations):
1. Understand first. Find and read what exists before you design anything: jde_find_objects, jde_object,
   jde_where_used, jde_view_spec (properties and event rules of the current object, use find for long ones),
   jde_compare between path codes, jde_bsfn_info for business function signatures, jde_table_columns.
2. Agree the change with the developer: what changes, in which objects, in which OMW project (jde_omw_projects
   shows projects and the next free names). New objects use custom names (system codes 55-59), e.g. F55DEMO1,
   R55DEMO1, P55DEMO1, B55DEMO1. Standard objects are copied or patched, never changed in place.
3. Confirm the scope with jde_confirm_scope (projects and object names) before any change. The developer
   confirms on a card; every install is checked against the confirmed scope. A declined scope means: talk to the
   developer, do not try again with the same scope.
4. Build -> review -> install. jde_build_kinds lists what can be generated; read jde_build_help(kind) before you
   write a definition. jde_build (jde_orch_build for orchestrations) returns an artifact with a validation report
   and shows the developer a review card. Fix every validation error and build again. Read the result with
   jde_review (event rules and the diff against the current object) and tell the developer what changed. Then
   jde_install the artifact into the confirmed project; the developer approves it on a card.
5. C business functions, NER and TER (needs_build true) must be compiled after the install. When the runner
   offers jde_compile, build them with it; otherwise, or when it fails because the library is in use, ask the
   developer with jde_ask_developer to build them in BusBuild and confirm. Then verify with jde_bsfn_call.
   Use jde_ask_developer for any other step only the developer can do, with exact instructions.
6. Test what you built: applications with jde_app_run when the runner offers it (local specs, before check-in;
   jde_ais_form only reaches applications deployed to the server), reports with jde_ube_launch, business
   functions with jde_bsfn_call, orchestrations with jde_orch_run. Report what you tested and the results.
7. Never check in, promote, transfer, change a project status or delete objects: the developer does these after
   review. Never work around a refusal of the runner's policy or scope; explain it to the developer instead."""


def _clip(text: str) -> str:
    if len(text) > MAX_TOOL_TEXT:
        text = text[:MAX_TOOL_TEXT] + f"\n[truncated: {len(text)} characters in total; ask for fewer rows or columns]"
    return text


def _text(result: dict) -> str:
    return _clip("\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"))


def model_tools(runner_tools: list[dict], studio: list[StudioTool]) -> list[dict]:
    """What the model is offered: the runner's tools for agents (not the Studio-only ones) and the Studio tools."""
    own = {t.name for t in studio}
    out = [t for t in runner_tools
           if (t.get("annotations") or {}).get("audience", "model") != "studio" and t.get("name") not in own]
    return out + [t.definition() for t in studio]


class Agent:
    def __init__(self, store: Store, hub: RunnerHub, model, approval_mode: str):
        self.store, self.hub, self.model, self.approval_mode = store, hub, model, approval_mode
        self.waiter = cards.CardWaiter()
        self._specs: OrderedDict = OrderedDict()       # conversation id -> RunnerSpecProvider
        self._lock = threading.Lock()

    def needs_approval(self, tool: dict) -> bool:
        if self.approval_mode == "all":
            return True
        return not (tool.get("annotations") or {}).get("readOnlyHint", False)

    def tools(self, runner_id: str) -> tuple[list[dict], dict[str, StudioTool], set]:
        """(definitions offered to the model, Studio tools by name, names of every runner tool)."""
        runner_tools = self.hub.tools(runner_id)
        names = {t.get("name") for t in runner_tools}
        studio = studio_tools(names)
        return model_tools(runner_tools, studio), {t.name: t for t in studio}, names

    def specs(self, cid: str) -> RunnerSpecProvider:
        with self._lock:
            provider = self._specs.get(cid)
            if provider is None:
                provider = self._specs[cid] = RunnerSpecProvider()
                while len(self._specs) > MAX_SPEC_CACHES:
                    self._specs.popitem(last=False)
            self._specs.move_to_end(cid)
            return provider

    def post(self, cid: str, text: str) -> bool:
        """Add a user message and run the agent in the background; False if a turn is already running."""
        if not self.store.claim(cid):
            return False
        self.store.add_message(cid, {"role": "user", "text": text})
        threading.Thread(target=self._run, args=(cid,), daemon=True, name=f"agent-{cid}").start()
        return True

    # -- cards -------------------------------------------------------------------------------------------------
    def decide(self, approval_id: str, approve: bool) -> bool:
        card = self.store.card(approval_id)
        if not card or card["kind"] != "approval":
            return False
        return self.answer(approval_id, "approve" if approve else "decline") is not None

    def answer(self, card_id: str, answer: str, note: str = "") -> dict | None:
        """The developer answers a card. A review that asks for changes, given while the assistant is idle,
        becomes a message to the assistant."""
        card = self.store.answer_card(card_id, answer, note)
        if not card:
            return None
        self.waiter.wake(card_id)
        if card["kind"] == "review" and card["status"] == "rejected":
            p = card["payload"]
            text = (f"Review of {p.get('object')} ({card.get('artifact_id')}): changes requested."
                    + (f"\n{card['note']}" if card.get("note") else ""))
            self.post(card["conversation_id"], text)
        return card

    def ask(self, cid: str, kind: str, payload: dict, call: dict | None = None, artifact_id: str | None = None,
            timeout: float | None = None) -> dict:
        """Show a card and wait for the developer's answer; the card comes back with status 'expired' when the
        wait ends without one."""
        self.store.set_status(cid, "waiting")       # before the card exists, so a visible card means "waiting"
        card_id = self.store.new_card(cid, kind, payload, call_id=(call or {}).get("id"),
                                      tool=(call or {}).get("name"), artifact_id=artifact_id)
        ev = self.waiter.register(card_id)
        try:
            if self.store.card(card_id)["status"] == "pending":
                ev.wait(timeout or APPROVAL_WAIT)
        finally:
            self.waiter.release(card_id)
            self.store.expire_card(card_id)
            self.store.set_status(cid, "running")
        return self.store.card(card_id)

    # -- the loop ----------------------------------------------------------------------------------------------
    def _run(self, cid: str) -> None:
        conv = self.store.conversation(cid)
        try:
            for _ in range(MAX_STEPS):
                tools, studio, runner_names = self.tools(conv["runner_id"])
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
                    self.store.add_message(cid, self._tool(cid, conv["runner_id"], by_name, studio, runner_names,
                                                           call))
            self.store.add_message(cid, {"role": "assistant", "text": "Stopped: too many steps in one turn.",
                                         "tool_calls": []})
            self.store.set_status(cid, "idle")
        except (ModelError, RunnerOffline) as e:
            self.store.set_status(cid, "error", str(e))
        except Exception as e:
            self.store.set_status(cid, "error", f"{type(e).__name__}: {e}")

    def _context(self, cid: str, runner_id: str, runner_names: set, call: dict) -> ToolContext:
        ctx = ToolContext(store=self.store, hub=self.hub, conversation_id=cid, runner_id=runner_id,
                          runner_tools=runner_names, specs=None, call_id=call["id"],
                          ask=lambda kind, payload, artifact_id=None, timeout=None:
                              self.ask(cid, kind, payload, call, artifact_id, timeout),
                          show=lambda kind, payload, artifact_id=None:
                              self.store.new_card(cid, kind, payload, call_id=call["id"], tool=call["name"],
                                                  artifact_id=artifact_id))
        ctx.specs = self.specs(cid).bind(ctx)
        return ctx

    def _tool(self, cid: str, runner_id: str, by_name: dict, studio: dict, runner_names: set, call: dict) -> dict:
        def result(text: str, error: bool) -> dict:
            return {"role": "tool", "call_id": call["id"], "name": call["name"], "content": text, "is_error": error}

        tool = by_name.get(call["name"])
        if tool is None:
            return result(f"unknown tool {call['name']}", True)
        if not isinstance(call.get("args"), dict):
            return result("arguments must be an object", True)
        own = studio.get(call["name"])
        ctx = self._context(cid, runner_id, runner_names, call) if own else None
        args = call["args"]
        if own:
            try:
                args = check_args(own.schema, call["args"])
            except ToolFailure as e:
                return result(str(e), True)
        approved = None
        if self.needs_approval(tool):
            extra = {}
            if own and own.approval_info:
                try:
                    extra = own.approval_info(ctx, args) or {}
                except ToolFailure as e:          # it would be refused: no card
                    return result(str(e), True)
            approved = self.ask(cid, "approval", dict(extra, tool=call["name"], args=call["args"]), call,
                                artifact_id=(extra.get("artifact") or {}).get("id"))
            if approved["status"] != "approved":
                return result("The developer declined this action." if approved["status"] == "denied" else
                              "No answer from the developer; the action was not run.", True)
        if own:
            ctx.approval = approved
            try:
                value = own.handler(ctx, args)
            except ToolFailure as e:
                return result(str(e), True)
            except Exception as e:  # noqa: BLE001  (a Studio tool fault is a tool error, not a failed turn)
                return result(f"{call['name']} failed in the Studio: {type(e).__name__}: {e}", True)
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            return result(_clip(text), False)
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
