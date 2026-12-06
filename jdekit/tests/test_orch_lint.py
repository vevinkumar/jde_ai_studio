import io
import json
import unittest
import zipfile

from tests.helpers import FIXTURES

from jdekit import orch

TS = 1764979200
ORCH = "Orchestrations/DEMO_ORCH_GetAddressNames.xml"
NAMES = "ServiceRequests/DEMO_DREQ_AddressNames.xml"
PREP = "ServiceRequests/DEMO_GRVY_PrepAddressNames.xml"


def good():
    d = json.loads((FIXTURES / "orch_address_names.json").read_text(encoding="utf-8"))
    return orch.build(d, timestamp=TS)


def rewrite(data, changes=None, drop=(), add=None):
    """A copy of the zip with entries edited (name -> function of text), dropped or added."""
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in src.namelist():
            if n in drop:
                continue
            text = src.read(n).decode("utf-8")
            if changes and n in changes:
                text = changes[n](text)
            z.writestr(n, text)
        for n, text in (add or {}).items():
            z.writestr(n, text)
    return buf.getvalue()


class LintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.zip = good()

    def lint(self, **kw):
        return orch.lint(rewrite(self.zip, **kw))

    def assertError(self, res, text):
        self.assertTrue(any(text in e for e in res["errors"]), res["errors"])

    def assertWarning(self, res, text):
        self.assertTrue(any(text in w for w in res["warnings"]), res["warnings"])

    def test_clean(self):
        res = orch.lint(self.zip)
        self.assertEqual((res["errors"], res["warnings"]), ([], []))
        self.assertEqual(len(res["objects"]), 5)

    def test_version(self):
        res = self.lint(changes={ORCH: lambda t: t.replace("<version>v3</version>", "<version>v2</version>")})
        self.assertError(res, "version v2, expected v3")

    def test_output_script(self):
        res = self.lint(changes={ORCH: lambda t: t.replace(
            "<variableTypes/>", "<groovyOutputScript>return x</groovyOutputScript>\n  <variableTypes/>")})
        self.assertError(res, "groovyOutputScript")

    def test_missing_directory_entry(self):
        self.assertError(self.lint(drop=("ServiceRequests/",)), "no directory entry ServiceRequests/")

    def test_entry_outside_directories(self):
        self.assertWarning(self.lint(add={"README.txt": "x"}), "README.txt: outside")

    def test_list_without_include_empty(self):
        res = self.lint(changes={NAMES: lambda t: t.replace(
            "<includeEmptyQueryValues>true", "<includeEmptyQueryValues>false")})
        self.assertError(res, "Include Empty Query Values")

    def test_unfed_variable(self):
        res = self.lint(changes={ORCH: lambda t: t.replace('output="${From}"', 'output="${Other}"')})
        self.assertError(res, "uses ${From}, which no transformation of the step feeds")

    def test_list_column_transformation(self):
        res = self.lint(changes={ORCH: lambda t: t.replace('input="AT1" output="AT1"', 'input="AT1" output="XX"')})
        self.assertError(res, "needs a transformation to AT1")

    def test_omw_mismatch(self):
        res = self.lint(changes={NAMES: lambda t: t.replace("SRE_2512069002CUST", "SRE_2512069099CUST")})
        self.assertError(res, "references SRE_2512069002CUST, the zip has SRE_2512069099CUST")

    def test_output_repeats_input(self):
        res = self.lint(changes={PREP: lambda t: t.replace('variableName="Q_From_Name"', 'variableName="From_Name"')})
        self.assertError(res, "repeats the orchestration input From_Name")

    def test_duplicate_output(self):
        # two top-level steps mapping the same output: copy the mapped step's mappings to the first step
        text = zipfile.ZipFile(io.BytesIO(self.zip)).read(ORCH).decode()
        start = text.index("\n      <outputMappings>\n") + 1
        end = text.index("\n      </outputMappings>\n") + len("\n      </outputMappings>\n")
        changed = text.replace("      <outputMappings/>\n", text[start:end], 1)
        res = orch.lint(rewrite(self.zip, changes={ORCH: lambda t: changed}))
        self.assertError(res, "output ErrorMessage mapped by DEMO_GRVY_PrepAddressNames and "
                              "DEMO_GRVY_ShapeAddressNames")

    def test_missing_step_object(self):
        res = self.lint(drop=("ServiceRequests/DEMO_DREQ_AddressTypeCounts.xml",))
        self.assertWarning(res, "DEMO_DREQ_AddressTypeCounts (SRE_2512069003CUST) is not in the zip")

    def test_groovy_size_and_style(self):
        long_line = "// " + "x" * 25000 + "\n"
        res = self.lint(changes={PREP: lambda t: t.replace("<groovyMethod>", "<groovyMethod>" + long_line)})
        self.assertError(res, "more than 24575")
        mid = "// " + "x" * 22500 + "\n"
        res = self.lint(changes={PREP: lambda t: t.replace("<groovyMethod>", "<groovyMethod>" + mid)})
        self.assertWarning(res, "keep it under")
        res = self.lint(changes={PREP: lambda t: t.replace("<groovyMethod>", "<groovyMethod>a = b ?: c; /* x */ &gt;")})
        self.assertWarning(res, "Elvis operator")
        self.assertWarning(res, "block comment")
        self.assertWarning(res, "&gt;")

    def test_bad_omw_name(self):
        res = self.lint(changes={ORCH: lambda t: t.replace("ORC_2512069001CUST", "ORC_X1")})
        self.assertWarning(res, "does not look like ORC_")

    def test_rule_checks(self):
        d = json.loads((FIXTURES / "orch_step_types.json").read_text(encoding="utf-8"))
        data = orch.build(d, timestamp=TS)
        orch_name = "Orchestrations/DEMO_ORCH_StepTypes.xml"
        res = orch.lint(rewrite(data, changes={orch_name: lambda t: t.replace(
            'input="Run_Report" output="Run_Report"', 'input="Run_Report" output="Other"')}))
        self.assertWarning(res, "rule DEMO_RULE_RunReport tests Run_Report")
        res = orch.lint(rewrite(data, changes={"Rules/DEMO_RULE_RunReport.xml": lambda t: t.replace(
            "<value>Run_Report</value>", "<value>Unknown_Var</value>")}))
        self.assertError(res, "tests Unknown_Var, which no transformation of the step feeds")
        res = orch.lint(rewrite(data, changes={"Rules/DEMO_RULE_RunReport.xml": lambda t: t.split("<conditions>")[0]
                                               + "</Rule>\n"}))
        self.assertError(res, "rule without conditions")

    def test_not_a_zip(self):
        with self.assertRaises(orch.ZipFormatError):
            orch.lint(b"not a zip")
        with self.assertRaises(orch.ZipFormatError):
            orch.inspect(rewrite(self.zip, add={"Orchestrations/x.xml": "<a><b></a>"}))
        doctype = "<?xml version='1.0'?><!DOCTYPE a [<!ENTITY e 'x'>]><a>&e;</a>"
        with self.assertRaises(orch.ZipFormatError):
            orch.inspect(rewrite(self.zip, add={"Orchestrations/y.xml": doctype}))

    def test_empty_zip(self):
        buf = io.BytesIO()
        zipfile.ZipFile(buf, "w").close()
        self.assertError(orch.lint(buf.getvalue()), "holds no orchestration")

    def test_inspect(self):
        res = orch.inspect(self.zip)
        self.assertNotIn("raw", res)
        sr = {s["name"]: s for s in res["service_requests"]}
        self.assertEqual(sr["DEMO_DREQ_AddressNames"]["steps"][0]["conditions"][0]["operator"], "LIST")
        self.assertTrue(sr["DEMO_DREQ_AddressNames"]["steps"][0]["include_empty"])
        self.assertEqual(sr["DEMO_GRVY_PrepAddressNames"]["steps"][0]["array"], "Types")
        o = res["orchestrations"][0]
        self.assertEqual([i["name"] for i in o["inputs"]], ["Search_Type", "From_Name"])
        self.assertFalse(o["output_script"])


if __name__ == "__main__":
    unittest.main()
