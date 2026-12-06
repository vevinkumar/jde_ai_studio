"""Studio development tools: tool filtering, cards, artifacts, build -> review -> install, scope, developer actions."""
import json
import unittest
from contextlib import ExitStack

from tests.fakes import (BUILD_TOOLS, READ_TOOLS, FakeHub, Harness, b64, calls, close_all, err, export_handler,
                         make_zip, patch_jdekit, sha)
from jde_studio.agent import model_tools
from jde_studio.tools import available, registry

CURRENT = {"R55DEMO1": {"er": ["If BC AN8 is not blank", "Do Section"], "columns": ["AN8", "ALPH"]},
           "F55DEMO1": {"er": [], "columns": ["AN8", "ALPH", "MCU"]}}


def build_hub(**extra) -> FakeHub:
    handlers = {
        "jde_spec_export": export_handler(CURRENT),
        "jde_dd_item": lambda a: [{"found": True, "alias": a["items"][0], "data_type": "Math Numeric", "size": "8",
                                   "decimals": "0", "c_name": "mnAddressNumber",
                                   "texts": [{"LNGP": "", "DSCR": "Address Number"}]}],
        "jde_scope_set": lambda a: {"scope": dict(a, confirmed_at="2026-01-01T00:00:00")},
        "jde_omw_restore_par": lambda a: {"restored": a["object"], "project": a["project"], "verified": True},
        "jde_omw_version_specs": lambda a: {"object": a["object"], "version": a["version"], "saved": True},
        "jde_orch_import": lambda a: {"imported": ["demo_orch"]},
        "jde_bsfn_call": lambda a: {"function": a.get("function"), "return_code": 0, "outputs": {}, "errors": []},
        "jde_probe": lambda a: {"ok": True},
    }
    handlers.update(extra)
    return FakeHub(handlers=handlers)


class ToolFiltering(unittest.TestCase):
    def test_model_sees_model_runner_tools_and_studio_tools(self):
        studio = available({t["name"] for t in BUILD_TOOLS})
        names = [t["name"] for t in model_tools(BUILD_TOOLS, studio)]
        for hidden in ("jde_spec_export", "jde_scope_set", "jde_omw_restore_par", "jde_orch_import"):
            self.assertNotIn(hidden, names)
        for shown in ("jde_query", "jde_bsfn_call", "jde_omw_save", "jde_build", "jde_review", "jde_install",
                      "jde_confirm_scope", "jde_ask_developer", "jde_view_spec", "jde_compare",
                      "jde_orch_build", "jde_build_kinds", "jde_build_help"):
            self.assertIn(shown, names)
        self.assertEqual(len(names), len(set(names)))

    def test_read_only_runner_hides_write_studio_tools(self):
        studio = {t.name for t in available({t["name"] for t in READ_TOOLS})}
        self.assertNotIn("jde_install", studio)
        self.assertNotIn("jde_confirm_scope", studio)
        self.assertIn("jde_view_spec", studio)             # jde_spec_export is a read tool
        self.assertIn("jde_ask_developer", studio)
        self.assertIn("jde_build", studio)
        older = {t.name for t in available({"jde_probe", "jde_query"})}
        self.assertNotIn("jde_view_spec", older)
        self.assertNotIn("jde_compare", older)

    def test_only_install_writes(self):
        self.assertEqual([t.name for t in registry().values() if t.writes], ["jde_install"])
        d = registry()["jde_install"].definition()
        self.assertFalse(d["annotations"]["readOnlyHint"])

    def test_studio_only_runner_tool_cannot_be_called_by_the_model(self):
        h = Harness([calls(("jde_scope_set", {"projects": ["PRJ100_01"], "names": ["R55DEMO1"]}))], build_hub())
        h.say("set the scope")
        h.idle()
        self.assertTrue(h.results()["jde_scope_set"]["is_error"])
        self.assertEqual(h.hub.called("jde_scope_set"), [])

    def test_prompt_has_development_workflow(self):
        h = Harness([], build_hub())
        h.say("hello")
        h.idle()
        self.assertIn("jde_confirm_scope", h.model.system)
        self.assertIn("jde_ask_developer", h.model.system)
        self.assertIn("Never check in", h.model.system)
        self.assertIn("Columns are JDE aliases", h.model.system)


class Cards(unittest.TestCase):
    def test_approval_for_runner_write_tool(self):
        h = Harness([calls(("jde_bsfn_call", {"function": "DemoFunction", "inputs": {}}))], build_hub())
        h.say("call it")
        card = h.pending("approval")
        self.assertEqual(card["payload"]["tool"], "jde_bsfn_call")
        self.assertEqual(h.store.conversation(h.cid)["status"], "waiting")
        self.assertEqual(h.hub.called("jde_bsfn_call"), [])
        self.assertIsNotNone(h.agent.answer(card["id"], "approve"))
        h.idle()
        self.assertFalse(h.results()["jde_bsfn_call"]["is_error"])
        self.assertEqual(len(h.hub.called("jde_bsfn_call")), 1)
        self.assertIsNone(h.agent.answer(card["id"], "decline"), "a card is answered once")

    def test_declined_approval(self):
        h = Harness([calls(("jde_bsfn_call", {"function": "DemoFunction"}))], build_hub())
        h.say("call it")
        card = h.pending("approval")
        self.assertIsNone(h.agent.answer(card["id"], "done"), "answers must fit the card kind")
        self.assertTrue(h.agent.decide(card["id"], False))
        h.idle()
        self.assertIn("declined", h.results()["jde_bsfn_call"]["content"])
        self.assertEqual(h.hub.called("jde_bsfn_call"), [])

    def test_read_tool_needs_no_card(self):
        h = Harness([calls(("jde_probe", {}))], build_hub())
        h.say("probe")
        h.idle()
        self.assertEqual(h.store.cards(h.cid), [])

    def test_approval_all_mode_covers_studio_tools(self):
        h = Harness([calls(("jde_ask_developer", {"instructions": "Open P55DEMO1"}))], build_hub(),
                    approval="all")
        h.say("ask me")
        h.agent.answer(h.pending("approval")["id"], "approve")
        h.agent.answer(h.pending("action")["id"], "done")
        h.idle()
        self.assertEqual([c["kind"] for c in h.store.cards(h.cid)], ["approval", "action"])

    def test_scope_confirmation_calls_scope_set(self):
        args = {"projects": ["prj100_01"], "names": ["R55DEMO1", "R55DEMO*"], "note": "new report"}
        h = Harness([calls(("jde_confirm_scope", args))], build_hub())
        h.say("scope")
        card = h.pending("scope")
        self.assertEqual(card["payload"], {"projects": ["PRJ100_01"], "names": ["R55DEMO1", "R55DEMO*"],
                                           "note": "new report"})
        self.assertEqual(h.hub.called("jde_scope_set"), [])
        h.agent.answer(card["id"], "confirm", "only the report")
        h.idle()
        sent = h.hub.called("jde_scope_set")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["projects"], ["PRJ100_01"])
        self.assertEqual(sent[0]["names"], ["R55DEMO1", "R55DEMO*"])
        self.assertIn("only the report", sent[0]["note"])
        res = json.loads(h.results()["jde_confirm_scope"]["content"])
        self.assertTrue(res["confirmed"])
        self.assertEqual(res["scope"]["projects"], ["PRJ100_01"])

    def test_scope_declined(self):
        h = Harness([calls(("jde_confirm_scope", {"projects": ["PRJ100_01"], "names": ["R55DEMO1"]}))],
                    build_hub())
        h.say("scope")
        h.agent.answer(h.pending("scope")["id"], "decline", "use PRJ100_02")
        h.idle()
        r = h.results()["jde_confirm_scope"]
        self.assertTrue(r["is_error"])
        self.assertIn("use PRJ100_02", r["content"])
        self.assertEqual(h.hub.called("jde_scope_set"), [])

    def test_scope_bad_names_refused_before_card(self):
        h = Harness([calls(("jde_confirm_scope", {"projects": ["PRJ100_01"], "names": ["R55;DROP"]}))],
                    build_hub())
        h.say("scope")
        h.idle()
        self.assertTrue(h.results()["jde_confirm_scope"]["is_error"])
        self.assertEqual(h.store.cards(h.cid), [])

    def test_developer_action_waits(self):
        h = Harness([calls(("jde_ask_developer", {"instructions": "Build B55DEMO1 in BusBuild, then confirm",
                                                     "title": "Build B55DEMO1"}))], build_hub())
        h.say("go")
        card = h.pending("action")
        self.assertEqual(card["payload"]["title"], "Build B55DEMO1")
        self.assertNotIn("jde_ask_developer", h.results())
        h.agent.answer(card["id"], "failed", "BusBuild: 2 errors in B55DEMO1.c")
        h.idle()
        res = json.loads(h.results()["jde_ask_developer"]["content"])
        self.assertEqual(res["status"], "failed")
        self.assertIn("2 errors", res["note"])

    def test_unanswered_card_expires(self):
        from jde_studio import agent as agent_mod
        h = Harness([calls(("jde_bsfn_call", {"function": "X"}))], build_hub())
        old = agent_mod.APPROVAL_WAIT
        agent_mod.APPROVAL_WAIT = 0.2
        try:
            h.say("x")
            h.idle()
        finally:
            agent_mod.APPROVAL_WAIT = old
        self.assertEqual(h.store.cards(h.cid)[0]["status"], "expired")
        self.assertIn("No answer", h.results()["jde_bsfn_call"]["content"])


class BuildFlow(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        patch_jdekit(self.stack)
        self.addCleanup(self.stack.close)

    def run_build(self, definition, kind="demo", hub=None):
        h = Harness([calls(("jde_build", {"kind": kind, "definition": definition}))], hub or build_hub())
        h.say("build it")
        h.idle()
        r = h.results()["jde_build"]
        return h, r, json.loads(r["content"]) if not r["is_error"] else None

    def test_kinds_and_help(self):
        h = Harness([calls(("jde_build_kinds", {})), calls(("jde_build_help", {"kind": "demo"})),
                     calls(("jde_build_help", {"kind": "orch"})), calls(("jde_build_help", {"kind": "nope"}))],
                    build_hub())
        h.say("kinds")
        msgs = h.idle()
        tools = [m for m in msgs if m["role"] == "tool"]
        kinds = json.loads(tools[0]["content"])["kinds"]
        self.assertIn("demo", kinds)
        self.assertIn("orch", kinds)
        self.assertIn("name, er", json.loads(tools[1]["content"])["definition_help"])
        self.assertIn("orchestration definition", json.loads(tools[2]["content"])["definition_help"])
        self.assertTrue(tools[3]["is_error"])

    def test_build_review_install(self):
        definition = {"name": "R55DEMO1", "er": ["If BC AN8 is not blank", "Do Section", "Set ALPH"],
                      "table": "F55DEMO1", "dd": "AN8"}
        hub = build_hub()
        h = Harness([calls(("jde_build", {"kind": "demo", "definition": definition})), None, None], hub)
        art_holder = {}

        def review_step(messages, tools):
            built = json.loads(messages[-1]["content"])
            art_holder["id"] = built["artifact_id"]
            return calls(("jde_review", {"artifact_id": built["artifact_id"]}))

        def install_step(messages, tools):
            return calls(("jde_install", {"artifact_id": art_holder["id"], "project": "prj100_01"}))

        h.model.steps[1:] = [review_step, install_step]
        h.say("build R55DEMO1")
        approval = h.pending("approval")
        built = json.loads(h.results()["jde_build"]["content"])
        self.assertTrue(built["validation"]["ok"])
        self.assertEqual(built["object"], "R55DEMO1")
        self.assertIn("3 columns", built["summary"])          # layout of F55DEMO1 read through the runner
        self.assertIn("dd AN8", built["summary"])             # data dictionary item through jde_dd_item
        self.assertTrue(built["compared_with_current"])
        self.assertEqual(built["diff_lines"], 1)
        review = json.loads(h.results()["jde_review"]["content"])
        self.assertIn("+ Set ALPH", review["diff"])
        self.assertIn("Set ALPH", review["describe"]["event_rules"])
        self.assertEqual(review["developer_review"]["status"], "pending")
        # the install waits for approval, bound to the artifact's hash
        self.assertEqual(approval["payload"]["artifact"]["sha256"], built["sha256"])
        self.assertEqual(approval["payload"]["artifact"]["route"], "jde_omw_restore_par")
        self.assertEqual(hub.called("jde_omw_restore_par"), [])
        h.agent.answer(approval["id"], "approve")
        h.idle()
        sent = hub.called("jde_omw_restore_par")[0]
        self.assertEqual(sent["project"], "PRJ100_01")
        self.assertEqual(sent["object"], "R55DEMO1")
        self.assertEqual(sent["type"], "UBE")
        self.assertEqual(sha(__import__("base64").b64decode(sent["par_b64"])), sent["sha256"])
        self.assertEqual(sent["sha256"], built["sha256"])
        self.assertNotIn("files_b64", sent)
        installed = json.loads(h.results()["jde_install"]["content"])
        self.assertTrue(installed["installed"])
        self.assertFalse(installed["needs_build"])
        art = h.store.artifact(art_holder["id"])
        self.assertEqual(art["status"], "installed")
        self.assertEqual(art["install"]["project"], "PRJ100_01")
        self.assertEqual(h.store.artifact_cards(art["id"])[0]["status"], "accepted")
        # spec exports are cached per conversation: F55DEMO1 once, R55DEMO1 once
        exported = [a["object"] for a in hub.called("jde_spec_export")]
        self.assertEqual(sorted(exported), ["F55DEMO1", "R55DEMO1"])

    def test_bsfn_needs_build_and_sends_source(self):
        hub = build_hub()
        steps = [calls(("jde_build", {"kind": "demo_bsfn", "definition": {"name": "B55DEMO1"}}))]
        h = Harness(steps, hub)

        def install_step(messages, tools):
            return calls(("jde_install", {"artifact_id": json.loads(messages[-1]["content"])["artifact_id"],
                                          "project": "PRJ100_01"}))

        def action_step(messages, tools):
            return calls(("jde_ask_developer", {"instructions": "Build B55DEMO1 in BusBuild, then confirm"}))

        h.model.steps += [install_step, action_step,
                          calls(("jde_bsfn_call", {"function": "DemoFunction", "inputs": {}}))]
        h.say("new bsfn")
        h.agent.answer(h.pending("approval")["id"], "approve")
        h.agent.answer(h.pending("action")["id"], "done", "built without errors")
        h.agent.answer(h.wait(lambda: next((c for c in h.store.cards(h.cid) if c["kind"] == "approval"
                                            and c["status"] == "pending"), None))["id"], "approve")
        h.idle()
        built = json.loads(h.results()["jde_build"]["content"])
        self.assertTrue(built["needs_build"])
        self.assertEqual(built["files"], ["B55DEMO1.c", "B55DEMO1.h"])
        self.assertIn("new object", built["compare_note"])
        sent = hub.called("jde_omw_restore_par")[0]
        self.assertEqual(sorted(sent["files_b64"]), ["B55DEMO1.c", "B55DEMO1.h"])
        installed = json.loads(h.results()["jde_install"]["content"])
        self.assertTrue(installed["needs_build"])
        self.assertIn("BusBuild", installed["next"])
        self.assertEqual(len(hub.called("jde_bsfn_call")), 1)

    def test_version_routes_to_version_specs(self):
        h = Harness([calls(("jde_build", {"kind": "demo_version",
                                          "definition": {"name": "R55DEMO1", "version": "VER0001"}}))], build_hub())

        def install_step(messages, tools):
            return calls(("jde_install", {"artifact_id": json.loads(messages[-1]["content"])["artifact_id"],
                                          "project": "PRJ100_01"}))

        h.model.steps.append(install_step)
        h.say("version")
        h.agent.answer(h.pending("approval")["id"], "approve")
        h.idle()
        sent = h.hub.called("jde_omw_version_specs")[0]
        self.assertEqual((sent["object"], sent["version"], sent["project"]), ("R55DEMO1", "VER0001", "PRJ100_01"))
        self.assertIn("specs_b64", sent)
        self.assertEqual(h.hub.called("jde_omw_restore_par"), [])

    def test_orchestration_build_and_import(self):
        h = Harness([calls(("jde_orch_build", {"definition": {"name": "demo_orch", "steps": ["s1"]}}))],
                    build_hub())

        def install_step(messages, tools):
            return calls(("jde_install", {"artifact_id": json.loads(messages[-1]["content"])["artifact_id"]}))

        h.model.steps.append(install_step)
        h.say("orch")
        h.agent.answer(h.pending("approval")["id"], "approve")
        h.idle()
        built = json.loads(h.results()["jde_orch_build"]["content"])
        self.assertEqual(built["kind"], "orch")
        self.assertEqual(built["validation"]["warnings"], ["no tests defined"])
        sent = h.hub.called("jde_orch_import")[0]
        self.assertEqual(sorted(sent), ["sha256", "zip_b64"])
        self.assertIn("jde_orch_run", json.loads(h.results()["jde_install"]["content"])["next"])
        self.assertEqual(h.hub.called("jde_spec_export"), [])

    def test_validation_errors_block_install(self):
        h, r, built = self.run_build({"name": "R55DEMO1", "er": ["Set BAD"]})
        self.assertFalse(built["validation"]["ok"])
        self.assertIn("fix the definition", built["next"])
        h.model.steps.append(calls(("jde_install", {"artifact_id": built["artifact_id"], "project": "PRJ100_01"})))
        h.say("install anyway")
        h.idle()
        res = h.results()["jde_install"]
        self.assertTrue(res["is_error"])
        self.assertIn("failed validation", res["content"])
        self.assertEqual(h.hub.called("jde_omw_restore_par"), [])
        self.assertEqual([c["kind"] for c in h.store.cards(h.cid)], ["review"], "no approval card")

    def test_rejected_review_blocks_install_and_reaches_the_model(self):
        h, r, built = self.run_build({"name": "R55DEMO1", "er": ["Do Section"]})
        card = h.store.artifact_cards(built["artifact_id"])[0]
        self.assertEqual(card["id"], built["review_card"])
        self.assertEqual(card["payload"]["object"], "R55DEMO1")
        h.model.steps.append(calls(("jde_install", {"artifact_id": built["artifact_id"], "project": "PRJ100_01"})))
        h.agent.answer(card["id"], "reject", "keep the old heading")       # posts a message to the idle agent
        h.wait(lambda: h.model.steps == [])
        msgs = h.idle()
        user = [m for m in msgs if m["role"] == "user"]
        self.assertIn("changes requested", user[-1]["text"])
        self.assertIn("keep the old heading", user[-1]["text"])
        res = h.results()["jde_install"]
        self.assertTrue(res["is_error"])
        self.assertIn("keep the old heading", res["content"])

    def test_rebuild_supersedes_open_review(self):
        h, r, first = self.run_build({"name": "R55DEMO1", "er": ["Do Section"]})
        h.model.steps.append(calls(("jde_build", {"kind": "demo", "definition": {"name": "R55DEMO1", "er": []}})))
        h.say("again")
        h.idle()
        cards = h.store.cards(h.cid)
        self.assertEqual([c["status"] for c in cards], ["expired", "pending"])
        self.assertEqual(len(h.store.artifacts(h.cid)), 2)

    def test_build_errors_are_tool_errors(self):
        h, r, built = self.run_build({"er": []})
        self.assertTrue(r["is_error"])
        self.assertIn("name is required", r["content"])
        h, r, built = self.run_build({"name": "R55DEMO1"}, kind="nope")
        self.assertTrue(r["is_error"])
        self.assertIn("unknown kind", r["content"])
        h, r, built = self.run_build({"name": "R55DEMO2", "table": "F55NONE"})
        self.assertTrue(r["is_error"])
        self.assertIn("F55NONE", r["content"])

    def test_install_needs_project_and_known_artifact(self):
        h, r, built = self.run_build({"name": "R55DEMO1", "er": ["Do Section"]})
        h.model.steps += [calls(("jde_install", {"artifact_id": built["artifact_id"]})),
                          calls(("jde_install", {"artifact_id": "art_000000000000", "project": "PRJ100_01"}))]
        h.say("install")
        msgs = h.idle()
        errors = [m["content"] for m in msgs if m["role"] == "tool" and m["name"] == "jde_install"]
        self.assertIn("project is required", errors[0])
        self.assertIn("unknown artifact", errors[1])

    def test_view_spec_and_compare(self):
        objects = dict(CURRENT, R55DEMO9={"by_pathcode": {
            "DV920": {"er": ["Line one", "Line two", "Set X"]},
            "PD920": {"er": ["Line one", "Line two"]}}})
        hub = build_hub(jde_spec_export=export_handler(objects))
        h = Harness([calls(("jde_view_spec", {"object": "R55DEMO1", "find": "Section"}),
                           ("jde_compare", {"object": "R55DEMO9", "from_pathcode": "PD920", "to_pathcode": "DV920"}),
                           ("jde_compare", {"object": "R55DEMO1", "from_pathcode": "PD920", "to_pathcode": "DV920"}),
                           ("jde_view_spec", {"object": "R55NONE"}))], hub)
        h.say("read")
        msgs = h.idle()
        tools = [m for m in msgs if m["role"] == "tool"]
        view = json.loads(tools[0]["content"])
        self.assertEqual(view["object"]["object"], "R55DEMO1")
        self.assertIn("Do Section", view["object"]["event_rules"])
        cmp_ = json.loads(tools[1]["content"])
        self.assertEqual(cmp_["diff"], "+ Set X")
        self.assertFalse(cmp_["identical"])
        self.assertTrue(json.loads(tools[2]["content"])["identical"])
        self.assertTrue(tools[3]["is_error"])
        self.assertIn("not checked in", tools[3]["content"])

    def test_long_results_are_cut(self):
        objects = {"R55BIG": {"er": [f"line {i} " + "x" * 80 for i in range(2000)]}}
        h = Harness([calls(("jde_view_spec", {"object": "R55BIG"}))],
                    build_hub(jde_spec_export=export_handler(objects)))
        h.say("big")
        h.idle()
        content = h.results()["jde_view_spec"]["content"]
        self.assertLess(len(content), 60_000)
        self.assertIn("truncated", json.loads(content))


class SpecProvider(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        patch_jdekit(self.stack)
        self.addCleanup(self.stack.close)

    def provider(self, hub):
        from jde_studio.tools import RunnerSpecProvider, ToolContext
        from tests.fakes import RUNNER
        ctx = ToolContext(store=None, hub=hub, conversation_id="cnv_x", runner_id=RUNNER,
                          runner_tools={t["name"] for t in hub.tool_list}, specs=None, ask=None, show=None)
        return RunnerSpecProvider().bind(ctx)

    def test_table_layout_cached(self):
        hub = build_hub()
        p = self.provider(hub)
        t = p.table("f55demo1")
        self.assertEqual([c["alias"] for c in t["columns"]], ["AN8", "ALPH", "MCU"])
        p.table("F55DEMO1")
        self.assertEqual(len(hub.called("jde_spec_export")), 1)
        self.assertEqual(hub.called("jde_spec_export")[0], {"object": "F55DEMO1", "type": "TBLE"})

    def test_missing_layouts_raise_spec_error(self):
        from jdekit.specs import SpecError
        p = self.provider(build_hub())
        with self.assertRaises(SpecError):
            p.table("F55NONE")
        with self.assertRaises(SpecError):
            p.view("F55DEMO1")          # the export has a table layout, no view layout

    def test_hash_mismatch_is_refused(self):
        from jdekit.specs import SpecError

        def bad(args):
            par = make_zip({"object.txt": "F55DEMO1"})
            return {"object": "F55DEMO1", "par_b64": b64(par), "sha256": "0" * 64}

        p = self.provider(build_hub(jde_spec_export=bad))
        with self.assertRaisesRegex(SpecError, "SHA-256"):
            p.table("F55DEMO1")

    def test_dd_shape(self):
        hub = build_hub()
        p = self.provider(hub)
        d = p.dd("an8")
        self.assertEqual((d["alias"], d["type"], d["length"], d["decimals"], d["c_name"], d["description"]),
                         ("AN8", "MathNumeric", 8, 0, "mnAddressNumber", "Address Number"))
        p.dd("AN8")
        self.assertEqual(len(hub.called("jde_dd_item")), 1)
        p2 = self.provider(build_hub(jde_dd_item=lambda a: [{"item": "XXX", "found": False}]))
        self.assertIsNone(p2.dd("XXX"))

    def test_waits_for_jobs(self):
        state = {"n": 0}
        real = export_handler(CURRENT)

        def slow(args):
            return {"job_id": "j1", "op": "jde_spec_export", "status": "running", "hint": "still running"}

        def status(args):
            state["n"] += 1
            if state["n"] < 2:
                return {"job_id": "j1", "status": "running", "hint": "still running"}
            return real({"object": "F55DEMO1", "type": "TBLE"})

        hub = build_hub(jde_spec_export=slow, jde_job_status=status)
        p = self.provider(hub)
        self.assertEqual(p.table("F55DEMO1")["name"], "F55DEMO1")
        self.assertEqual(state["n"], 2)
        self.assertEqual(hub.called("jde_job_status")[0]["job_id"], "j1")

    def test_runner_without_export(self):
        from jdekit.specs import SpecError
        hub = FakeHub(tools=[t for t in READ_TOOLS if t["name"] != "jde_spec_export"], handlers={})
        p = self.provider(hub)
        with self.assertRaisesRegex(SpecError, "does not offer jde_spec_export"):
            p.table("F55DEMO1")
        self.assertEqual(hub.calls, [])


class Errors(unittest.TestCase):
    def test_unknown_arguments_and_studio_faults(self):
        h = Harness([calls(("jde_ask_developer", {"instructions": "x", "bogus": 1}),
                           ("jde_ask_developer", {}))], build_hub())
        h.say("x")
        msgs = h.idle()
        tools = [m for m in msgs if m["role"] == "tool"]
        self.assertIn("unknown argument bogus", tools[0]["content"])
        self.assertIn("instructions is required", tools[1]["content"])
        self.assertEqual(h.store.cards(h.cid), [])

    def test_runner_tool_error_passes_through(self):
        h = Harness([calls(("jde_probe", {}))], build_hub(jde_probe=lambda a: err("not signed in")))
        h.say("x")
        h.idle()
        self.assertTrue(h.results()["jde_probe"]["is_error"])


def tearDownModule():
    close_all()


if __name__ == "__main__":
    unittest.main()


class NextStepTests(unittest.TestCase):
    def test_compile_and_app_run_when_the_runner_offers_them(self):
        from jde_studio.tools.workflow import _next_step
        bsfn = {"kind": "bsfn", "object": "B55DEMO1", "needs_build": True}
        appl = {"kind": "appl", "object": "P55DEMO1", "needs_build": False}
        self.assertIn("jde_ask_developer", _next_step(bsfn))
        self.assertIn("jde_compile", _next_step(bsfn, {"jde_compile"}))
        self.assertIn("jde_app_run", _next_step(appl, {"jde_app_run"}))
        self.assertIn("deployed", _next_step(appl))
