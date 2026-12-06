import io
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile

from tests.helpers import FIXTURES

from jdekit import orch

TS = 1764979200          # 2025-12-06 00:00 UTC: fixes updateTime and placeholder OMW names


def fixture(name):
    return json.loads((FIXTURES / f"orch_{name}.json").read_text(encoding="utf-8"))


def entries(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def xml(data, name):
    return ET.fromstring(entries(data)[name].encode("utf-8"))


class AddressNamesBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = fixture("address_names")
        cls.zip = orch.build(cls.d, timestamp=TS)
        cls.files = entries(cls.zip)

    def test_layout(self):
        self.assertEqual(list(self.files)[:2], ["ServiceRequests/", "Orchestrations/"])
        self.assertEqual(sorted(n for n in self.files if not n.endswith("/")), [
            "Orchestrations/DEMO_ORCH_GetAddressNames.xml",
            "ServiceRequests/DEMO_DREQ_AddressNames.xml",
            "ServiceRequests/DEMO_DREQ_AddressTypeCounts.xml",
            "ServiceRequests/DEMO_GRVY_PrepAddressNames.xml",
            "ServiceRequests/DEMO_GRVY_ShapeAddressNames.xml"])
        self.assertNotIn("Rules/", self.files)

    def test_deterministic(self):
        self.assertEqual(orch.build(self.d, timestamp=TS), self.zip)

    def test_definition_not_changed(self):
        before = json.dumps(self.d, sort_keys=True)
        orch.build(self.d, timestamp=TS)
        self.assertEqual(json.dumps(self.d, sort_keys=True), before)

    def test_orchestration(self):
        root = xml(self.zip, "Orchestrations/DEMO_ORCH_GetAddressNames.xml")
        self.assertEqual(root.tag, "Orchestration")
        self.assertEqual(root.findtext("version"), "v3")
        self.assertEqual(root.findtext("omwObjectName"), "ORC_2512069001CUST")
        self.assertEqual(root.findtext("productCode"), "55")
        self.assertEqual(root.findtext("updateTime"), str(TS * 1000))
        self.assertIsNone(root.find("groovyOutputScript"))
        ins = root.findall("inputTypes/inputTypes")
        self.assertEqual([(i.findtext("name"), i.get("type"), i.get("required")) for i in ins],
                         [("Search_Type", "String", "false"), ("From_Name", "String", "false")])
        steps = root.findall("orchestrationSteps/orchestrationSteps")
        self.assertEqual([(s.get("type"), s.get("subType"), s.findtext("stepId")) for s in steps],
                         [("ServiceRequest", "CUSTOM", "1"), ("ServiceRequest", "DATA_REQUEST", "2"),
                          ("ServiceRequest", "DATA_REQUEST", "3"), ("ServiceRequest", "CUSTOM", "4")])
        # raw output only on the data steps read as '<step>.output'
        self.assertEqual([s.findtext("includeRawOutput") for s in steps], ["false", "true", "true", "false"])
        # output mappings only on the mapped (last Groovy) step
        self.assertEqual([len(s.find("outputMappings")) for s in steps], [0, 0, 0, 1])
        out = orch.inspect(self.zip)["orchestrations"][0]
        last = out["steps"][-1]
        self.assertEqual(last["outputs"], ["ErrorMessage", "Rows_Returned", "Truncated"])
        self.assertEqual(last["arrays"], ["Rows"])

    def test_transformations(self):
        root = xml(self.zip, "Orchestrations/DEMO_ORCH_GetAddressNames.xml")
        steps = root.findall("orchestrationSteps/orchestrationSteps")
        trs = [(t.get("input"), t.get("output")) for t in steps[1].findall("transformations/transformations")]
        # the ${From} feed plus the LIST column transformation added by build
        self.assertEqual(trs, [("Q_From_Name", "${From}"), ("AT1", "AT1")])
        prep = [(t.get("input"), t.get("output")) for t in steps[0].findall("transformations/transformations")]
        self.assertIn(("User Id", "Signed_In_User"), prep)

    def test_data_request(self):
        root = xml(self.zip, "ServiceRequests/DEMO_DREQ_AddressNames.xml")
        self.assertEqual(root.tag, "ServiceRequest")
        dr = root.find("serviceRequestSteps/serviceRequestSteps/dataRequest")
        self.assertEqual(dr.findtext("targetName"), "F0101")
        self.assertEqual(dr.findtext("targetType"), "table")
        self.assertEqual(dr.findtext("dataServiceType"), "BROWSE")
        self.assertEqual(dr.findtext("includeEmptyQueryValues"), "true")
        self.assertEqual(dr.findtext("maxPageSize"), "200")
        self.assertEqual(dr.findtext("returnControlIDs"), "F0101.AN8|F0101.ALPH|F0101.AT1")
        self.assertEqual(dr.findtext("variableNames"), "AN8 [F0101]|ALPH [F0101]|AT1 [F0101]")
        conds = [c for c in dr.iter("condition") if c.find("controlId") is not None]
        self.assertEqual([(c.findtext("controlId"), c.findtext("operator"), c.findtext("operatorString"))
                          for c in conds], [("F0101.AT1", "12", "LIST"), ("F0101.ALPH", "18", "GREATER_EQUAL")])
        self.assertEqual(conds[0].findtext("arrayName"), "Types")
        self.assertEqual(conds[0].findtext("columnName"), "AT1")
        self.assertEqual(conds[1].findtext("value/value/content"), "${From}")

    def test_aggregation(self):
        dr = xml(self.zip, "ServiceRequests/DEMO_DREQ_AddressTypeCounts.xml").find(
            "serviceRequestSteps/serviceRequestSteps/dataRequest")
        self.assertEqual(dr.findtext("dataServiceType"), "AGGREGATION")
        self.assertEqual(dr.findtext("pageSize"), "0")
        agg = dr.find("aggregation")
        self.assertEqual(agg.findtext("aggregations/aggregations/column"), "F0101.AN8")
        self.assertEqual(agg.findtext("aggregations/aggregations/aggregation"), "COUNT")
        self.assertEqual(agg.findtext("groupBy/groupBy/column"), "F0101.AT1")
        self.assertEqual(agg.findtext("groupBy/groupBy/description"), "false")
        self.assertEqual(agg.findtext("orderBy/orderBy/direction"), "DESC")

    def test_groovy_request(self):
        raw = self.files["ServiceRequests/DEMO_GRVY_PrepAddressNames.xml"]
        # only & and < are escaped in the script, as the Studio writes it
        self.assertIn("HashMap&lt;String, Object> main(OrchestrationAttributes orchAttr", raw)
        self.assertNotIn("&gt;", raw.split("<groovyMethod>")[1].split("</groovyMethod>")[0])
        st = ET.fromstring(raw.encode()).find("serviceRequestSteps/serviceRequestSteps")
        self.assertEqual(st.get("type"), "customServiceRequest")
        self.assertEqual(st.findtext("groovyMethod"), self.d["steps"][0]["script"])
        self.assertEqual([a.get("name") for a in st.findall("attributesToSet/attributesToSet")],
                         ["Search_Type", "From_Name", "Signed_In_User"])
        self.assertEqual([o.get("variableName") for o in st.findall("outputs/outputs")],
                         ["Validation_Error", "Q_From_Name", "Types"])
        self.assertEqual(st.findtext("array"), "Types")
        self.assertEqual([o.get("variableName") for o in st.findall("arrayOutputs/arrayOutputs")], ["AT1"])

    def test_objects(self):
        objs = orch.objects(self.d, TS)
        self.assertEqual([(o["type"], o["name"], o["omw"]) for o in objs][:2],
                         [("ORCH", "DEMO_ORCH_GetAddressNames", "ORC_2512069001CUST"),
                          ("SREQ", "DEMO_GRVY_PrepAddressNames", "SRE_2512069001CUST")])
        self.assertEqual(len({o["omw"] for o in objs}), 5)
        self.assertEqual({o["omw"] for o in objs}, {o["omw"] for o in orch.lint(self.zip)["objects"]})


class StepTypesBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = fixture("step_types")
        cls.zip = orch.build(cls.d, timestamp=TS)
        cls.files = entries(cls.zip)

    def test_layout_and_lint(self):
        self.assertEqual(list(self.files)[:3], ["Rules/", "ServiceRequests/", "Orchestrations/"])
        res = orch.lint(self.zip)
        self.assertEqual(res["errors"], [])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("DEMO_ORCH_GetAddressName", res["warnings"][0])

    def test_rule_branches(self):
        root = xml(self.zip, "Orchestrations/DEMO_ORCH_StepTypes.xml")
        self.assertEqual(root.findtext("omwObjectName"), "ORC_2612010001CUST")
        top = root.findall("orchestrationSteps/orchestrationSteps")
        self.assertEqual([s.get("type") for s in top], ["Rule", "Rule", "ServiceRequest"])
        then = top[0].findall("trueActions/trueActions")
        self.assertEqual([(s.get("type"), s.findtext("name")) for s in then],
                         [("ServiceRequest", "DEMO_BSFN_GetParentAddress"),
                          ("ServiceRequest", "DEMO_FREQ_WorkWithAddresses"),
                          ("Orchestration", "DEMO_ORCH_GetAddressName")])
        self.assertIsNotNone(top[0].find("falseActions"))
        self.assertEqual(len(top[0].find("falseActions")), 0)
        # step ids number every step in definition order, nested ones included
        ids = [s.findtext("stepId") for s in root.iter() if s.tag in ("orchestrationSteps", "trueActions")
               and s.find("stepId") is not None]
        self.assertEqual(sorted(ids, key=int), ["1", "2", "3", "4", "5", "6", "7"])
        self.assertEqual(then[1].findtext("includeRawOutput"), "true")
        insp = orch.inspect(self.zip)["orchestrations"][0]
        self.assertEqual([s["nested"] for s in insp["steps"]], [False, True, True, True, False, True, False])

    def test_rule_xml(self):
        root = xml(self.zip, "Rules/DEMO_RULE_HasAddress.xml")
        self.assertEqual(root.tag, "Rule")
        self.assertEqual(root.get("matchType"), "matchAll")
        c = root.find("conditions/conditions")
        self.assertEqual((c.get("operator"), c.get("type")), ("!=", "String"))
        self.assertEqual(c.findtext("value1/value"), "Address_Number")
        self.assertEqual(c.findtext("value2/value"), "jde__blank")
        self.assertEqual(c.find("value2").get("type"), "")

    def test_bsfn(self):
        st = xml(self.zip, "ServiceRequests/DEMO_BSFN_GetParentAddress.xml").find(
            "serviceRequestSteps/serviceRequestSteps")
        self.assertEqual(st.findtext("objectName"), "B0100002")
        self.assertEqual(st.findtext("functionName"), "GetParentAddress")
        self.assertEqual(st.findtext("dataStructureName"), "D0100381")
        # every member that is not only returned is an input
        self.assertEqual([b.findtext("name") for b in st.findall("bsfnInputs/bsfnInputs")],
                         ["szOrganizationTypeStructur", "mnAddressNumber"])
        ret = st.find("bsfnReturnControls/bsfnReturnControls")
        self.assertEqual((ret.findtext("controlID"), ret.findtext("variable"), ret.findtext("type")),
                         ("2", "Parent_Number", "Numeric"))

    def test_form(self):
        root = xml(self.zip, "ServiceRequests/DEMO_FREQ_WorkWithAddresses.xml")
        self.assertEqual(root.findtext("appStack"), "true")
        st = root.find("serviceRequestSteps/serviceRequestSteps")
        self.assertEqual((st.get("type"), st.get("appOID")), ("formRequest", "P01012_W01012B"))
        acts = st.findall("formActions/formActions")
        self.assertEqual([(a.get("type"), a.findtext("mappedTo") or a.findtext("controlID"), a.findtext("action"))
                          for a in acts],
                         [("input", "54", "SetControlValue"), ("input", "1[19]", "SetQBEValue"),
                          ("action", "15", "DoAction"), ("action", "return", None)])
        self.assertEqual(st.findtext("returnControlIDs"), "1[19,20]")
        self.assertEqual(st.findtext("maxPageSize"), "10")
        self.assertIsNone(st.find("version"))

    def test_report(self):
        ube = xml(self.zip, "ServiceRequests/DEMO_RPT_LaunchDemo.xml").find(
            "serviceRequestSteps/serviceRequestSteps/launchUBERequest")
        self.assertEqual((ube.findtext("reportName"), ube.findtext("reportVersion")), ("R55DEMO1", "XJDE0001"))
        self.assertEqual(ube.findtext("jdeLog"), "true")
        self.assertIsNone(ube.find("jdeDebugLog"))
        self.assertEqual(ube.findtext("reportLoggingLevel"), "6")
        self.assertEqual(ube.findtext("fireAndForget"), "true")

    def test_literal_transformation(self):
        root = xml(self.zip, "Orchestrations/DEMO_ORCH_StepTypes.xml")
        form = [s for s in root.iter("trueActions") if s.findtext("name") == "DEMO_FREQ_WorkWithAddresses"][0]
        trs = {t.get("output"): (t.get("input"), t.get("defaultValue"))
               for t in form.findall("transformations/transformations")}
        self.assertEqual(trs, {"Search_Type_Filter": ("", "*"), "AN8": ("Address_Number", "")})


class Help(unittest.TestCase):
    def test_help_mentions_every_step_type(self):
        text = orch.definition_help()
        for kind in ("groovy", "data", "bsfn", "form", "report", "rule", "orchestration", "existing"):
            self.assertIn(kind, text)
        self.assertIn("main(OrchestrationAttributes orchAttr, HashMap inputMap)", text)


if __name__ == "__main__":
    unittest.main()
