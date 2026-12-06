import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
import zipfile

from tests.helpers import SRC
from tests.test_ais_support import PASSWORD, FakeServer, fixture, write_config

from jde_runner import scope as scope_mod
from jde_runner.ais import credentials
from jde_runner.config import load_policy, load_profile
from jde_runner.context import Context, OpError
from jde_runner.features import ais as feature
from jde_runner.features import registry
from jde_runner.ops import run_tool

SCRIPT = ("import com.oracle.e1.common.OrchestrationAttributes;\n"
          "HashMap<String, Object> main(OrchestrationAttributes orchAttr, HashMap inputMap)\n{\n"
          "    HashMap<String, Object> returnMap = new HashMap<String, Object>();\n"
          "    returnMap.put(\"ErrorMessage\", \"\" + inputMap.get(\"{name}\"));\n"
          "    return returnMap;\n}}\n")


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def _sr(name, omw, script=None):
    body = (f"<serviceRequestSteps><serviceRequestSteps type=\"customServiceRequest\"><groovyMethod>"
            f"{script.replace('&', '&amp;').replace('<', '&lt;')}</groovyMethod></serviceRequestSteps>"
            "</serviceRequestSteps>") if script else "<serviceRequestSteps/>"
    return (f"<?xml version='1.0' encoding='UTF-8'?>\n<ServiceRequest><omwObjectName>{omw}</omwObjectName>"
            f"<name>{name}</name>{body}</ServiceRequest>")


def demo_zip() -> bytes:
    return make_zip({
        "ServiceRequests/": "", "Orchestrations/": "",
        "ServiceRequests/DEMO_GRVY_ShapeAddressNames.xml": _sr("DEMO_GRVY_ShapeAddressNames", "SRE_2512069004CUST",
                                                               SCRIPT.replace("{name}", "Raw_Shape_Input")),
        "ServiceRequests/DEMO_GRVY_PrepAddressNames.xml": _sr("DEMO_GRVY_PrepAddressNames", "SRE_2512069001CUST",
                                                              SCRIPT.replace("{name}", "Raw_Prep_Input")),
        "ServiceRequests/DEMO_DREQ_AddressNames.xml": _sr("DEMO_DREQ_AddressNames", "SRE_2512069002CUST"),
        "Orchestrations/DEMO_ORCH_GetAddressNames.xml":
            "<?xml version='1.0' encoding='UTF-8'?>\n<Orchestration><omwObjectName>ORC_2512069001CUST"
            "</omwObjectName><name>DEMO_ORCH_GetAddressNames</name><version>v3</version></Orchestration>"})


def zip_args(data: bytes, **kw) -> dict:
    return {"zip_b64": base64.b64encode(data).decode(), "sha256": hashlib.sha256(data).hexdigest(), **kw}


class AisToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()
        cls.store = credentials.MemoryCredentialStore()
        cls.store.write(cls.server.url, "DEMO", PASSWORD)
        cls._old_store = credentials._default
        credentials.set_default_store(cls.store)

    @classmethod
    def tearDownClass(cls):
        credentials.set_default_store(cls._old_store)
        cls.server.close()

    def setUp(self):
        self.fake = self.server.fake
        self.fake.__init__()
        self.ctx = self.context()

    def context(self, **kw):
        p, q, tmp = write_config(self.server.url, **kw)
        ctx = Context(load_profile(p), load_policy(q), "test")
        scope_mod.save(ctx.profile.work_dir if ctx.profile.work_dir.exists() else _mk(ctx.profile.work_dir),
                       {"projects": ["PRJ100_01U"], "names": ["DEMO_*"]})
        return ctx

    def run_tool(self, name, args, ctx=None):
        return run_tool(ctx or self.ctx, name, args)

    # -- registry ------------------------------------------------------------------------------------------------
    def test_registry(self):
        reg = registry()
        for name, access, audience, action in (("jde_ais_check", "read", "model", ""),
                                               ("jde_ais_form", "write", "model", "form_request"),
                                               ("jde_orch_import", "write", "studio", "orch_import"),
                                               ("jde_orch_run", "write", "model", "orch_run")):
            s = reg[name]
            self.assertEqual((s.access, s.audience, s.action, s.kernel), (access, audience, action, False))
            self.assertIn("wait_seconds", s.schema["properties"])

    # -- jde_ais_check -------------------------------------------------------------------------------------------
    def test_check(self):
        res = self.run_tool("jde_ais_check", {})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["default_environment"], "JDV920")
        self.assertEqual(res["ais_version"], "EnterpriseOne 9.2.26.1")
        self.assertTrue(res["writes_allowed"])
        self.assertEqual(res["sign_on"]["environment"], "JDV920")
        self.assertIn("plain http", res["warnings"][0])
        self.assertEqual(self.fake.tokens, set())

    def test_check_read_mode_and_problems(self):
        ctx = self.context(mode="read", write_envs=())
        res = self.run_tool("jde_ais_check", {}, ctx)
        self.assertTrue(res["ok"])
        self.assertFalse(res["writes_allowed"])
        self.fake.config = {}
        self.store.items.clear()
        try:
            res = self.run_tool("jde_ais_check", {})
            self.assertFalse(res["ok"])
            self.assertIn("ais-login", res["problem"])
        finally:
            self.store.write(self.server.url, "DEMO", PASSWORD)
        p, q, _ = write_config("http://127.0.0.1:9")
        res = run_tool(Context(load_profile(p), load_policy(q), "t"), "jde_ais_check", {})
        self.assertFalse(res["reachable"])

    def test_missing_settings(self):
        ctx = self.context()
        ctx.profile.sections.pop("ais")
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_ais_check", {}, ctx)
        self.assertIn("ais.url", str(cm.exception))

    # -- jde_ais_form --------------------------------------------------------------------------------------------
    def test_form(self):
        res = self.run_tool("jde_ais_form", {
            "form": "p01012_w01012b", "version": "zjde0001",
            "actions": [{"command": "SetControlValue", "control": "54", "value": "C"},
                        {"command": "SetQBEValue", "control": "1[19]", "value": ">1000"},
                        {"command": "DoAction", "control": "15"},
                        {"command": "SelectRow", "grid": "1", "row": 0}],
            "return_controls": "54|1[19,20]", "max_rows": 50, "find_on_entry": False,
            "form_inputs": {"12": 1001}})
        body = self.fake.body_of("/jderest/v2/formservice")[0]
        self.assertEqual(body["formName"], "P01012_W01012B")
        self.assertEqual(body["version"], "ZJDE0001")
        self.assertEqual(body["formActions"], [
            {"command": "SetControlValue", "controlID": "54", "value": "C"},
            {"command": "SetQBEValue", "controlID": "1[19]", "value": ">1000"},
            {"command": "DoAction", "controlID": "15"},
            {"command": "SelectRow", "controlID": "1.0"}])
        self.assertEqual((body["returnControlIDs"], body["maxPageSize"], body["findOnEntry"]),
                         ("54|1[19,20]", "50", "false"))
        self.assertEqual(body["formInputs"], [{"id": "12", "value": "1001"}])
        self.assertEqual((body["outputType"], body["aliasNaming"]), ("GRID_DATA", True))
        self.assertEqual(res["environment"], "JDV920")
        form = res["forms"][0]
        self.assertEqual(form["form"], "P01012_W01012B")
        self.assertEqual(form["fields"]["z_AT1_54"], {"title": "Search Type", "value": "C"})
        self.assertEqual(form["grid"]["records"], 2)
        self.assertEqual(form["grid"]["rows"][0]["z_AN8_19"], 1001)
        self.assertFalse(res["has_errors"])
        self.assertEqual(self.fake.tokens, set())

    def test_form_errors_and_grid_rows(self):
        self.fake.form_response = fixture("form_error")
        res = self.run_tool("jde_ais_form", {"form": "P55DEMO1_W55DEMO1A", "actions": [
            {"command": "SetGridRow", "grid": "1", "cells": {"24": "A", "26": 5}},
            {"command": "SetGridRow", "row": 2, "cells": {"24": "B"}},
            {"command": "DoAction", "control": "11"}]})
        acts = self.fake.body_of("/jderest/v2/formservice")[0]["formActions"]
        self.assertEqual(acts[0], {"gridAction": {"gridID": "1", "gridRowInsertEvents": [{"gridColumnEvents": [
            {"columnID": "24", "command": "SetGridCellValue", "value": "A"},
            {"columnID": "26", "command": "SetGridCellValue", "value": "5"}]}]}})
        self.assertEqual(acts[1]["gridAction"]["gridRowUpdateEvents"][0]["rowNumber"], 2)
        self.assertTrue(res["has_errors"])
        self.assertEqual(res["forms"][0]["errors"][0]["CODE"], "0002")
        self.assertNotIn("grid", res["forms"][0])

    def test_form_argument_refusals(self):
        bad = [{"form": "F0101"},
               {"form": "P01012_W01012B", "version": "BAD VERSION"},
               {"form": "P01012_W01012B", "actions": [{"command": "Delete"}]},
               {"form": "P01012_W01012B", "actions": [{"command": "SetControlValue", "control": "54"}]},
               {"form": "P01012_W01012B", "actions": [{"command": "DoAction", "control": "1[2]"}]},
               {"form": "P01012_W01012B", "actions": [{"command": "SelectRow", "row": -1}]},
               {"form": "P01012_W01012B", "actions": [{"command": "SetGridRow", "cells": {}}]},
               {"form": "P01012_W01012B", "actions": [{"command": "DoAction", "control": "15", "x": 1}]},
               {"form": "P01012_W01012B", "return_controls": "54;DROP"},
               {"form": "P01012_W01012B", "max_rows": 5000}]
        for args in bad:
            with self.assertRaises(OpError, msg=args):
                self.run_tool("jde_ais_form", args)
        self.assertEqual(self.fake.calls, [])

    def test_write_environment_guard(self):
        # AIS server of another environment
        self.fake.config = dict(self.fake.config, defaultEnvironment="JPD920")
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_ais_form", {"form": "P01012_W01012B"})
        self.assertIn("AIS server of JPD920", str(cm.exception))
        self.assertNotIn("/jderest/v2/tokenrequest", self.fake.paths())
        # configured environment not allowed
        self.fake.__init__()
        ctx = self.context(ais_extra={"environment": "JPY920"})
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_ais_form", {"form": "P01012_W01012B"}, ctx)
        self.assertIn("JPY920 is not a write environment", str(cm.exception))
        self.assertEqual(self.fake.calls, [])
        # signed on to an environment that is not allowed
        self.fake.__init__()
        self.fake.config = {}
        ctx = self.context(write_envs=("DV920",), ais_extra={"environment": "JDV920"})
        self.fake.login_env = "JPD920"
        self.fake.handle_orig = self.fake.handle

        def handle(method, path, headers, body):
            status, res = self.fake.handle_orig(method, path, headers, body)
            if path == "/jderest/v2/tokenrequest" and status == 200:
                res["environment"] = "JPD920"
            return status, res
        self.fake.handle = handle
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_ais_form", {"form": "P01012_W01012B"}, ctx)
        self.assertIn("signed on to JPD920", str(cm.exception))
        self.assertEqual(self.fake.tokens, set())
        self.assertNotIn("/jderest/v2/formservice", self.fake.paths())

    def test_read_mode_refuses_writes(self):
        ctx = self.context(mode="read")
        with self.assertRaises(OpError):
            self.run_tool("jde_ais_form", {"form": "P01012_W01012B"}, ctx)
        self.assertEqual(self.fake.calls, [])

    def test_no_default_environment(self):
        self.fake.config = {}
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_ais_form", {"form": "P01012_W01012B"})
        self.assertIn("set ais.environment", str(cm.exception))

    # -- jde_orch_import -----------------------------------------------------------------------------------------
    def test_import(self):
        data = demo_zip()
        res = self.run_tool("jde_orch_import", zip_args(data))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["environment"], "JDV920")
        self.assertEqual([i["file"] for i in res["imported"]],
                         ["DEMO_ORCH_GetAddressNames.xml", "DEMO_GRVY_ShapeAddressNames.xml"])
        self.assertEqual({s["file"] for s in res["skipped"]},
                         {"DEMO_DREQ_AddressNames.xml", "DEMO_GRVY_PrepAddressNames.xml"})
        self.assertEqual(self.fake.saved[0][0]["message"], "ready_to_submit")
        verify = {v["name"]: v for v in res["verify"]}
        self.assertTrue(verify["DEMO_ORCH_GetAddressNames"]["found"])
        self.assertEqual(verify["DEMO_GRVY_ShapeAddressNames"]["groovy"], "ok")
        self.assertEqual({r["name"]: r["studio"] for r in res["renamed"]},
                         {"DEMO_ORCH_GetAddressNames": "ORC_2612010001CUST",
                          "DEMO_GRVY_ShapeAddressNames": "SRE_2612010002CUST"})
        self.assertIn("renamed", res["next"])
        self.assertIn("/jderest/studio/importexport/uploadFile/DEMO_ORCH_GetAddressNames.zip/",
                      self.fake.paths()[2])
        self.assertEqual(self.fake.tokens, set())

    def test_import_overwrite_and_dry_run(self):
        res = self.run_tool("jde_orch_import", zip_args(demo_zip(), overwrite=True))
        self.assertEqual(len(res["imported"]), 3)
        self.fake.__init__()
        res = self.run_tool("jde_orch_import", zip_args(demo_zip(), dry_run=True))
        self.assertEqual(res["would_import"], ["DEMO_ORCH_GetAddressNames.xml", "DEMO_GRVY_ShapeAddressNames.xml"])
        self.assertEqual(self.fake.saved, [[]])
        self.assertEqual(res["imported"], [])

    def test_import_detects_dropped_groovy(self):
        self.fake.drop_groovy = True
        res = self.run_tool("jde_orch_import", zip_args(demo_zip()))
        self.assertFalse(res["ok"])
        verify = {v["name"]: v for v in res["verify"]}
        self.assertTrue(verify["DEMO_GRVY_ShapeAddressNames"]["groovy"].startswith("MISSING"))

    def test_import_refusals(self):
        data = demo_zip()
        args = zip_args(data)
        args["sha256"] = "0" * 64
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_orch_import", args)
        self.assertIn("sha256", str(cm.exception))
        with self.assertRaises(OpError):
            self.run_tool("jde_orch_import", {"zip_b64": "!!!", "sha256": "x"})
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_orch_import", zip_args(make_zip({"evil.txt": "x"})))
        self.assertIn("unexpected entry", str(cm.exception))
        ctx = self.context()
        scope_mod.save(ctx.profile.work_dir, {"projects": [], "names": ["DEMO_ORCH_*"]})
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_orch_import", zip_args(data), ctx)
        self.assertIn("not in the confirmed scope: DEMO_GRVY_ShapeAddressNames", str(cm.exception))
        scope_mod.save(ctx.profile.work_dir, {"projects": [], "names": ["DEMO_ORCH_*", "SRE_2512069*"]})
        self.run_tool("jde_orch_import", zip_args(data, dry_run=True), ctx)
        self.assertEqual(len([c for c in self.fake.calls if "uploadFile" in c[1]]), 1)

    # -- jde_orch_run --------------------------------------------------------------------------------------------
    def test_run(self):
        res = self.run_tool("jde_orch_run", {"name": "DEMO_ORCH_GetAddressNames",
                                             "inputs": {"Search_Type": "C", "Max": 5}})
        self.assertEqual(res["status"], "SUCCESS")
        self.assertEqual(res["seconds"], 1.2)
        self.assertEqual(res["response"]["Rows_Returned"], "2")
        self.assertEqual(res["response"]["received"], {"Search_Type": "C", "Max": 5})
        self.assertNotIn("jde__startTimestamp", res["response"])
        self.assertNotIn("passed", res)
        self.assertEqual(self.fake.tokens, set())

    def test_run_expect(self):
        res = self.run_tool("jde_orch_run", {"name": "DEMO_ORCH_GetAddressNames", "inputs": {},
                                             "expect": {"ErrorMessage": "", "Rows_Returned": "~[0-9]+",
                                                        "Rows": {"min_count": 1}}})
        self.assertTrue(res["passed"], res)
        res = self.run_tool("jde_orch_run", {"name": "DEMO_ORCH_GetAddressNames",
                                             "expect": {"Rows": {"count": 5}, "Truncated": "Y", "Nope": "1"}})
        self.assertFalse(res["passed"])
        self.assertEqual(len(res["problems"]), 3)
        res = self.run_tool("jde_orch_run", {"name": "DEMO_ORCH_GetAddressNames", "status": "ERROR"})
        self.assertFalse(res["passed"])

    def test_run_refusals(self):
        with self.assertRaises(OpError) as cm:
            self.run_tool("jde_orch_run", {"name": "OTHER_ORCH_X"})
        self.assertIn("not in the confirmed scope", str(cm.exception))
        for args in ({"name": "bad name"}, {"name": "DEMO_X", "inputs": {"a": [1]}},
                     {"name": "DEMO_X", "expect": "x"}):
            with self.assertRaises(OpError):
                self.run_tool("jde_orch_run", args)
        self.assertEqual(self.fake.calls, [])

    def test_mismatch(self):
        m = feature.mismatch
        self.assertIsNone(m("1", 1))
        self.assertIsNone(m("~D.*", "Demo"))
        self.assertIsNotNone(m("~D", "Demo"))
        self.assertIsNone(m({"count": 2}, '[{"a": 1}, {"a": 2}]'))
        self.assertIn("expected an array", m({"count": 1}, "x"))
        self.assertIn("bad regex", m("~(", "x"))
        self.assertIsNotNone(m(True, "true"))


def _mk(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


class CommandLineTests(unittest.TestCase):
    """ais-check and ais-login through python -m jde_runner (no saved password outside Windows)."""

    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def run_cli(self, command):
        p, q, _ = write_config(self.server.url)
        env = dict(os.environ, PYTHONPATH=str(SRC))
        return subprocess.run([sys.executable, "-m", "jde_runner", command, "--profile", str(p), "--policy", str(q)],
                              capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)

    def test_ais_check(self):
        r = self.run_cli("ais-check")
        out = json.loads(r.stdout)
        self.assertTrue(out["reachable"])
        self.assertEqual(out["default_environment"], "JDV920")
        if os.name != "nt":
            self.assertEqual(r.returncode, 1)
            self.assertFalse(out["ok"])

    def test_ais_login_needs_terminal(self):
        r = self.run_cli("ais-login")
        self.assertEqual(r.returncode, 1)
        self.assertIn("run it in a terminal", r.stderr)

    def test_existing_command_still_works(self):
        p, q, _ = write_config(self.server.url)
        env = dict(os.environ, PYTHONPATH=str(SRC))
        r = subprocess.run([sys.executable, "-m", "jde_runner", "count", "--profile", str(p), "--policy", str(q),
                            "F0010"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
