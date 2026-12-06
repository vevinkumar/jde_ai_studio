import copy
import json
import unittest

from tests.helpers import FIXTURES

from jdekit import orch

TS = 1764979200
SCRIPT = ("HashMap<String, Object> main(OrchestrationAttributes orchAttr, HashMap inputMap)\n"
          "{\n    HashMap<String, Object> m = new HashMap<String, Object>();\n    return m;\n}\n")


def base():
    return json.loads((FIXTURES / "orch_address_names.json").read_text(encoding="utf-8"))


def groovy(name, **kw):
    return {"type": "groovy", "name": name, "short": name, "script": SCRIPT, **kw}


def minimal(**kw):
    return {"name": "DEMO_ORCH_Min", "short": "minimal", "inputs": ["Address_Number"],
            "steps": [groovy("DEMO_GRVY_Min", **{"in": {"Address_Number": "Address_Number"}, "out": ["Result"]})],
            **kw}


class DefinitionTests(unittest.TestCase):
    def problems(self, d):
        with self.assertRaises(orch.DefinitionError) as cm:
            orch.build(d, timestamp=TS)
        return str(cm.exception)

    def assertProblem(self, d, text):
        msg = self.problems(d)
        self.assertIn(text, msg)

    def test_minimal(self):
        d = orch.check_definition(minimal(), TS)
        self.assertEqual(d["omw"], "ORC_2512069001CUST")
        self.assertEqual(d["steps"][0]["omw"], "SRE_2512069001CUST")
        self.assertEqual(d["outputs"], ["Result"])
        self.assertEqual(d["map_step"]["name"], "DEMO_GRVY_Min")
        self.assertTrue(orch.build(minimal(), timestamp=TS).startswith(b"PK"))

    def test_suffix_and_explicit_names(self):
        d = orch.check_definition(minimal(omw_suffix="", omw="ORC_2601010007CUST"), TS)
        self.assertEqual(d["omw"], "ORC_2601010007CUST")
        self.assertEqual(d["steps"][0]["omw"], "SRE_2512069001")
        self.assertProblem(minimal(omw_suffix="cust"), "omw_suffix")
        self.assertProblem(minimal(omw="SRE_2601010007CUST"), "'omw' missing or invalid")

    def test_required_keys(self):
        self.assertProblem({"steps": []}, "'name' missing")
        self.assertProblem(minimal(name="bad name"), "'name' missing or invalid")
        self.assertProblem(minimal(steps=[]), "no steps")
        msg = self.problems({"name": "X", "short": "x", "steps": [{"type": "nope", "name": "Y"}]})
        self.assertIn("type must be one of", msg)
        with self.assertRaises(orch.DefinitionError):
            orch.build("not a dict")

    def test_groovy_rules(self):
        d = minimal()
        d["steps"][0]["script"] = "println 'x'"
        self.assertProblem(d, "has no 'HashMap<String, Object> main(")
        d = minimal()
        del d["steps"][0]["script"]
        self.assertProblem(d, "'script' (the Groovy source text) is missing")
        d = minimal()
        d["steps"][0]["defaults"] = {"Other": "1"}
        self.assertProblem(d, "defaults for names that are not inputs")
        d = minimal()
        d["steps"][0]["array"] = {"name": "Rows", "columns": []}
        self.assertProblem(d, "array Rows has no columns")

    def test_namespace(self):
        d = minimal()
        d["steps"][0]["out"] = ["Address_Number"]
        self.assertProblem(d, "output Address_Number repeats the orchestration input")
        d = minimal()
        d["steps"].append(groovy("DEMO_GRVY_Two", out=["Result"]))
        self.assertProblem(d, "output Result repeats the output of DEMO_GRVY_Min")

    def test_sources(self):
        d = minimal()
        d["steps"][0]["in"] = {"X": "Nowhere"}
        self.assertProblem(d, "X <- Nowhere: not an orchestration input")
        d = minimal()
        d["steps"][0]["in"] = {"X": "DEMO_GRVY_Min.output"}
        self.assertProblem(d, "no earlier data, form, bsfn")
        d = minimal()
        d["steps"][0]["in"] = {"X": "=literal", "U": "User Id"}
        orch.check_definition(d, TS)

    def test_data_step_rules(self):
        d = base()
        d["steps"][1]["in"] = {}
        self.assertProblem(d, "conditions use ['${From}'] but 'in' does not feed them")
        d = base()
        d["steps"][1]["in"]["${Unused}"] = "Q_From_Name"
        self.assertProblem(d, "'in' feeds ['${Unused}'] that no condition uses")
        d = base()
        d["steps"][1]["where"][1][1] = "LIKE"
        self.assertProblem(d, "operator 'LIKE' is not one of")
        d = base()
        d["steps"][1]["where"][1] = ["F0101.ALPH", "BETWEEN", ["${From}"]]
        self.assertProblem(d, "BETWEEN: two values")
        d = base()
        d["steps"][1]["where"][0][2] = {"array": "Nope", "column": "AT1"}
        self.assertProblem(d, "no earlier Groovy step returns the array Nope")
        d = base()
        d["steps"][1]["where"][0][2] = {"array": "Types", "column": "XX"}
        self.assertProblem(d, "array Types has no column XX")
        d = base()
        d["steps"][1]["return"] = ["AN8"]
        self.assertProblem(d, "column 'AN8' must be TABLE.ALIAS")
        d = base()
        d["steps"][1]["out"] = ["X"]
        self.assertProblem(d, "a data step has no named outputs")
        d = base()
        d["steps"][2]["aggregation"] = {}
        self.assertProblem(d, "an AGGREGATION needs 'sum' or 'agg' columns")
        d = base()
        d["steps"][1]["aggregation"] = {"sum": ["F0101.AN8"]}
        self.assertProblem(d, "'aggregation' needs service AGGREGATION")
        d = base()
        d["steps"][1]["where"].append(["F0101.AN8", "EQUAL", [""]])
        self.assertProblem(d, "needs a list of non-blank values")

    def test_list_transformation_may_be_named(self):
        d = base()
        d["steps"][1]["in"]["AT1"] = "AT1"
        orch.check_definition(d, TS)

    def test_map(self):
        d = base()
        d["steps"][0]["map"] = True
        self.assertProblem(d, "only one step can have \"map\": true")
        d = base()
        d["steps"][1]["map"] = True
        del d["steps"][3]["map"]
        self.assertProblem(d, "only a Groovy step's outputs can be mapped")
        d = minimal()
        d["steps"] = [{"type": "existing", "name": "DEMO_DREQ_Shared", "omw": "SRE_2601010001CUST",
                       "sub_type": "DATA_REQUEST"}]
        self.assertProblem(d, "no Groovy step to map the orchestration outputs from")

    def test_existing(self):
        d = base()
        d["steps"].insert(2, {"type": "existing", "name": "DEMO_DREQ_AddressNames", "in": {"${From}": "Q_From_Name"}})
        d["steps"][4]["in"]["Again"] = "DEMO_DREQ_AddressNames.output"
        norm = orch.check_definition(d, TS)
        self.assertEqual(norm["steps"][2]["omw"], norm["steps"][1]["omw"])
        self.assertEqual(norm["steps"][2]["sub_type"], "DATA_REQUEST")
        entries = orch.inspect(orch.build(d, timestamp=TS))["entries"]
        files = [n for n in entries if n.startswith("ServiceRequests/DEMO_DREQ")]
        self.assertEqual(len(files), 2)
        d = minimal()
        d["steps"].insert(0, {"type": "existing", "name": "DEMO_CREQ_Shared"})
        self.assertProblem(d, "'omw' missing or invalid")
        d["steps"][0]["omw"] = "SRE_2601010001CUST"
        self.assertProblem(d, "'sub_type' missing or invalid")
        d["steps"][0]["sub_type"] = "CUSTOM"
        res = orch.lint(orch.build(d, timestamp=TS))
        self.assertTrue(any("DEMO_CREQ_Shared" in w for w in res["warnings"]))
        d = minimal()
        d["steps"].append(groovy("DEMO_GRVY_Min", out=["Other"]))
        self.assertProblem(d, "name used twice")

    def test_bsfn_form_report_rule(self):
        d = json.loads((FIXTURES / "orch_step_types.json").read_text(encoding="utf-8"))
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][0]["in"] = {"mnOther": "Address_Number"}
        self.assertProblem(bad, "'in' feeds ['mnOther'], which are not data structure members")
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][0]["members"]["mnAddressNumber"] = [3, "Integer"]
        self.assertProblem(bad, "member mnAddressNumber: [controlId,")
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][0]["returns"] = {"Parent_Number": "mnNope"}
        self.assertProblem(bad, "returns Parent_Number <- mnNope: not a member")
        bad = copy.deepcopy(d)
        del bad["steps"][0]["then"][1]["return"]
        self.assertProblem(bad, "'return': {'header'")
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][1]["fields"]["abc"] = "X"
        self.assertProblem(bad, "field 'abc': a control ID")
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][1]["in"]["Nope"] = "Address_Number"
        self.assertProblem(bad, "which are not field variables")
        bad = copy.deepcopy(d)
        bad["steps"][0]["then"][1]["actions"] = [["Find", "15"]]
        self.assertProblem(bad, "a button control ID")
        bad = copy.deepcopy(d)
        del bad["steps"][1]["then"][0]["version"]
        self.assertProblem(bad, "'version' missing or invalid")
        bad = copy.deepcopy(d)
        bad["steps"][1]["then"][0]["logging_level"] = 9
        self.assertProblem(bad, "'logging_level' is the UBE log level 0-6")
        bad = copy.deepcopy(d)
        bad["steps"][1]["in"] = {}
        self.assertProblem(bad, "when Run_Report: rule variables come from 'in'")
        bad = copy.deepcopy(d)
        bad["steps"][1]["when"] = [["Run_Report", "LIKE", "Y"]]
        self.assertProblem(bad, "operator 'LIKE' is not one of")
        bad = copy.deepcopy(d)
        bad["steps"][1]["then"] = []
        self.assertProblem(bad, "'then' and 'else' are both empty")
        bad = copy.deepcopy(d)
        del bad["steps"][0]["then"][2]["omw"]
        self.assertProblem(bad, "'omw' missing or invalid")

    def test_iterate(self):
        d = base()
        d["steps"].insert(3, {"type": "existing", "name": "DEMO_CREQ_PerType", "omw": "SRE_2601010001CUST",
                              "sub_type": "CUSTOM", "iterate": "Types", "in": {"Type": "AT1"}})
        norm = orch.check_definition(d, TS)
        self.assertEqual(norm["steps"][3]["iterate"], "Types")
        d["steps"][3]["iterate"] = "Nope"
        self.assertProblem(d, "iterate: no earlier Groovy step returns the array 'Nope'")

    def test_tests(self):
        d = base()
        d["tests"].append({"name": "bad", "in": {"Nope": "1"}, "expect": {"Other": "1", "Rows": {"size": 1},
                                                                         "ErrorMessage": "~("}})
        msg = self.problems(d)
        self.assertIn("['Nope'] are not orchestration inputs", msg)
        self.assertIn("['Other'] are not orchestration outputs", msg)
        self.assertIn("an array check is", msg)
        self.assertIn("bad regex", msg)
        d = base()
        d["tests"].append(dict(d["tests"][0]))
        self.assertProblem(d, "name used twice")
        norm = orch.check_definition(base(), TS)
        self.assertEqual(norm["tests"][0]["status"], "SUCCESS")

    def test_groovy_too_long(self):
        d = minimal()
        d["steps"][0]["script"] = SCRIPT + "// " + "x" * 25000 + "\n"
        self.assertProblem(d, "more than 24575")

    def test_every_problem_is_listed(self):
        d = minimal()
        d["steps"][0]["out"] = ["Address_Number"]
        d["steps"][0]["in"] = {"X": "Nowhere"}
        msg = self.problems(d)
        self.assertEqual(len(msg.splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
