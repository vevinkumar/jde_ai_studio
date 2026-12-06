import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from tests.helpers import DEMO_PROFILE

from jde_runner.config import ConfigError, load_policy, load_profile
from jde_runner.context import Context, OpError
from jde_runner.features import app as feature
from jde_runner.mcp.tools import public_list
from jde_runner.ops import run_tool
from jde_runner.webclient import AppRunError, FormSession, check_expect
from jde_runner.webclient.jsliteral import parse
from jde_runner.webclient.launch import layout_for, route_client_address

LAUNCH = "http://jas.example.test:8080/jde/E1VirtualClient/VCServlet?jdeloginvalue=SECRET&ClientAddress=10.0.0.5"


def page(title="Work With Demo", form="W55DEMO1A", body=""):
    return (f"<html><head><TITLE>{title}</TITLE></head><body><script>"
            f"JDEDTAFactory.createInstance(x,'E1PaneForm','/jde/E1VirtualClient.mafService','S1','7','','R1',"
            f"'{form}')</script>{body}</body></html>")


FIND_FORM = page(body=(
    '<INPUT ID=C0_17 TITLE="Company_CO" VALUE="00001">'
    '<INPUT TYPE=checkbox ID=C0_30 title="Active Only" checked>'
    '<SELECT name=0_40 id=C0_40 title="Shade"><OPTION VALUE=\'0\'>-- Select One --</OPTION>'
    '<OPTION SELECTED VALUE=\'1\'>Red</OPTION><OPTION VALUE=\'2\'>Green</OPTION></SELECT>'
    '<a ID="hc_Find" onclick="post(\'0_5\')">Find</a>'
    '<a ID="hc_Select" onclick="post(\'0_6\')">Select</a>'
    '<script>jdeWebGUIaddMenuItem("ROW","Revisions","javascript:post(\'0_51\');",1);'
    "var colLabels0_1 = new Array('Company','Name');"
    "var gridData0_1=new Array(new Array(0,0,'00001','Alpha'),new Array(0,0,'00007','Beta'));</script>"))
DETAIL_FORM = page("Demo Revisions", "W55DEMO1B", '<INPUT ID=C0_9 TITLE="Name_ALPH" VALUE="Beta">'
                                                  '<a ID="hc_OK" onclick="post(\'0_11\')">OK</a>')


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def open(self, url, data=None):
        fields = urllib.parse.parse_qs(data.decode(), keep_blank_values=True) if data else None
        self.calls.append((url, fields))
        if "jdeLoginAction=LOGOUT" in url:
            return ""
        if not self.responses:
            raise AssertionError(f"unexpected request {url}")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def evts(*events):
    return json.dumps({"EVTS": list(events)}).replace('"EVTS"', "EVTS")


class LiteralTests(unittest.TestCase):
    def test_js_literals(self):
        self.assertEqual(parse("{EVTS:[{EVT:203,ID:'0_1',VAL:'a\\tb'}],x:null,y:true}"),
                         {"EVTS": [{"EVT": 203, "ID": "0_1", "VAL": "a\tb"}], "x": None, "y": True})
        self.assertEqual(parse("new Array('A', new Array(1, 2.5), -3)"), ["A", [1, 2.5], -3])
        self.assertEqual(parse("'\\u0041b'"), "Ab")


class FormTests(unittest.TestCase):
    def test_launch_page_state(self):
        run = FormSession(FakeHttp([FIND_FORM]), LAUNCH)
        snap = run.snapshot()
        self.assertEqual(snap["form"], "W55DEMO1A")
        self.assertEqual(snap["values"]["Company_CO"], "00001")
        self.assertEqual(snap["values"]["Active Only"], "checked")
        self.assertEqual(snap["values"]["Shade"], "Red")
        self.assertIn("find", snap["buttons"])
        self.assertIn("revisions", snap["buttons"])
        self.assertEqual(snap["grids"]["0_1"]["rows"], [["00001", "Alpha"], ["00007", "Beta"]])

    def test_steps_post_browser_events_and_apply_results(self):
        http = FakeHttp([FIND_FORM,
                         evts({"EVT": 101, "ID": "0_17", "VAL": "00007"}),
                         evts({"EVT": 223, "ID": "0_1"},
                              {"EVT": 203, "ID": "0_1", "ROW": 0, "VAL": "0\t0\t00007\tBeta"}),
                         evts({"EVT": 1, "VAL": "/jde/E1VirtualClient.mafService?next=1"}),
                         DETAIL_FORM])
        run = FormSession(http, LAUNCH)
        run.step({"action": "set", "control": "Company_CO", "value": "00007"})
        posted = http.calls[-1][1]
        self.assertEqual(posted["0_cmd"], ["ctrlExit"])
        self.assertEqual(posted["0_ctrlID"], ["0_17"])
        self.assertEqual(posted["formOID"], ["W55DEMO1A"])
        run.step({"action": "press", "button": "Find"})
        self.assertEqual(http.calls[-1][1]["0_cmd"], ["0_5"])
        self.assertEqual(run.snapshot()["grids"]["0_1"]["rows"], [["00007", "Beta"]])
        run.step({"action": "select", "row": "00007"})
        self.assertEqual(run.form_oid, "W55DEMO1B")
        self.assertEqual(run.forms_seen, ["W55DEMO1A", "W55DEMO1B"])
        self.assertEqual(run.values["Name_ALPH"], "Beta")

    def test_combo_checkbox_cell_and_errors(self):
        err = "<table><tr><td>addError('a',x,'b','Company is invalid','c',1,2,'0001')</td></tr></table>"
        http = FakeHttp([FIND_FORM, evts(), evts(), evts({"EVT": 4, "VAL": err}, {"EVT": 113, "ID": "0_17",
                                                                                   "VAL": "#FF7C7C"})])
        run = FormSession(http, LAUNCH)
        run.step({"action": "set", "control": "Shade", "value": "green"})
        self.assertEqual(http.calls[-1][1]["0_cmd"], ["comboChange"])
        self.assertEqual(http.calls[-1][1]["0_ctrlVal"], ["2"])
        run.step({"action": "click", "control": "Active Only"})
        self.assertNotIn("0_ctrlVal", http.calls[-1][1])          # unchecking sends no value
        run.step({"action": "cell", "row": 1, "column": "Name", "value": "Gamma"})
        fields = http.calls[-1][1]
        self.assertEqual(fields["0_cmd"], ["egr0_1.1.1"])
        self.assertEqual(fields["1_ctrlID"], ["gce0_1.1.1"])
        snap = run.snapshot()
        self.assertEqual(snap["errors"], ["ERROR 0001: Company is invalid"])
        self.assertEqual(snap["error_controls"], ["Company_CO"])
        self.assertEqual(snap["grids"]["0_1"]["rows"][1], ["00007", "Gamma"])

    def test_bad_steps(self):
        run = FormSession(FakeHttp([FIND_FORM]), LAUNCH)
        with self.assertRaisesRegex(AppRunError, "no control titled"):
            run.step({"action": "set", "control": "Nope", "value": "1"})
        with self.assertRaisesRegex(AppRunError, "no button"):
            run.step({"action": "press", "button": "Launch"})
        with self.assertRaisesRegex(AppRunError, "no grid row"):
            run.step({"action": "select", "row": "99999"})
        with self.assertRaisesRegex(AppRunError, "unknown step"):
            run.step({"action": "post"})

    def test_no_form_redacts_token(self):
        with self.assertRaises(AppRunError) as cm:
            FormSession(FakeHttp(["<html><TITLE>Sign In</TITLE>jdeloginvalue=SECRET</html>"]), LAUNCH)
        self.assertNotIn("SECRET", str(cm.exception))

    def test_expect(self):
        run = FormSession(FakeHttp([FIND_FORM]), LAUNCH)
        snap = run.snapshot()
        self.assertEqual(check_expect(snap, {"rows": 2, "text": ["Beta"], "row_with": [{"company": "00007"}]}), [])
        problems = check_expect(snap, {"min_rows": 3, "row_with": [{"Company": "00009"}]})
        self.assertEqual(len(problems), 2)

    def test_layout_and_address(self):
        self.assertIn("set_form", layout_for("9.2.26.1"))
        with self.assertRaisesRegex(AppRunError, "not available for tools release 9.2.27"):
            layout_for("9.2.27.0")
        self.assertIn("ClientAddress=", route_client_address(LAUNCH))


def config(extended=("app_run",), mode="build", envs=("DEMO920",)):
    tmp = Path(tempfile.mkdtemp())
    profile = json.loads(DEMO_PROFILE.read_text())
    profile["fake_fixture"] = str((DEMO_PROFILE.parent / profile["fake_fixture"]).resolve())
    profile["runner"]["work_dir"] = str(tmp / "work")
    (tmp / "p.json").write_text(json.dumps(profile))
    (tmp / "q.json").write_text(json.dumps({"mode": mode, "allowed_datasources": ["*"],
                                            "write_environments": list(envs), "project_patterns": ["PRJ100*"],
                                            "extended_features": list(extended)}))
    return load_profile(tmp / "p.json"), load_policy(tmp / "q.json")


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.http = None
        feature.LAUNCHER = lambda ctx, app, form, version: LAUNCH + f"&OID={app}_{form}_{version}"
        feature.HTTP = lambda: self.http

    def tearDown(self):
        feature.LAUNCHER = feature.HTTP = None

    def run_tool(self, args, **cfg):
        profile, policy = config(**cfg)
        ctx = Context(profile, policy, "jde_app_run")
        try:
            return run_tool(ctx, "jde_app_run", args)
        finally:
            ctx.close()

    def test_listed_only_when_switched_on(self):
        on = {t["name"] for t in public_list(config()[1])}
        off = {t["name"] for t in public_list(config(extended=())[1])}
        self.assertIn("jde_app_run", on)
        self.assertNotIn("jde_app_run", off)
        with self.assertRaisesRegex(OpError, "extended feature 'app_run'"):
            self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A"}, extended=())

    def test_unknown_feature_in_policy(self):
        with self.assertRaisesRegex(ConfigError, "unknown 'ghidra'"):
            config(extended=("ghidra",))

    def test_run_with_expect(self):
        self.http = FakeHttp([FIND_FORM, evts(), evts()])
        res = self.run_tool({"application": "P55DEMO1_W55DEMO1A",
                             "steps": [{"action": "set", "control": "Company_CO", "value": "00007"},
                                       {"action": "press", "button": "Find"}],
                             "expect": {"min_rows": 1, "text": ["Alpha"]}})
        self.assertTrue(res["passed"], res["problems"])
        self.assertEqual(res["form"], "W55DEMO1A")
        self.assertEqual([s["step"] for s in res["steps"]], [0, 1])
        self.assertTrue(any("LOGOUT" in u for u, _ in self.http.calls))

    def test_failed_step_reports_state(self):
        self.http = FakeHttp([FIND_FORM])
        res = self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A",
                             "steps": [{"action": "press", "button": "Launch"}]})
        self.assertFalse(res["passed"])
        self.assertIn("no button", res["problems"][0])
        self.assertEqual(res["final"]["form"], "W55DEMO1A")

    def test_refusals(self):
        self.http = FakeHttp([FIND_FORM])
        with self.assertRaisesRegex(OpError, "writes are not allowed in environment DEMO920"):
            self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A"}, envs=("DV920",))
        with self.assertRaisesRegex(OpError, "read-only"):
            self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A"}, mode="read")
        with self.assertRaisesRegex(OpError, "application"):
            self.run_tool({"application": "R55DEMO1", "form": "W55DEMO1A"})
        with self.assertRaisesRegex(OpError, "action must be one of"):
            self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A", "steps": [{"action": "post"}]})
        with self.assertRaisesRegex(OpError, "unknown keys"):
            self.run_tool({"application": "P55DEMO1", "form": "W55DEMO1A", "expect": {"maybe": 1}})


if __name__ == "__main__":
    unittest.main()
