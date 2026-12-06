import unittest

from tests.test_dev_support import DevCase

from jde_runner.context import OpError
from jde_runner.kernel import ube as ku

MEMBERS = [{"item": 1, "name": "szCompany", "alias": "CO", "type": "String"},
           {"item": 2, "name": "mnAmount", "alias": "AMT", "type": "Math Numeric"},
           {"item": 3, "name": "cMode", "alias": "EV01", "type": "Character"},
           {"item": 4, "name": "jdAsOf", "alias": "DATE01", "type": "Date"}]


class PoTests(unittest.TestCase):
    def test_po_kind(self):
        self.assertEqual(ku.po_kind("mnAmount"), "Math Numeric")
        self.assertEqual(ku.po_kind("jdAsOf"), "Date")
        self.assertEqual(ku.po_kind("szName"), "String")
        self.assertEqual(ku.po_kind("cMode"), "Character")
        self.assertEqual(ku.po_kind("SearchTypeDefault"), "Other")
        self.assertEqual(ku.po_kind("summary"), "Other")

    def test_decode_with_ids(self):
        text = "00010|5.5|1|20261205\x001|T55DEMO1|1|2|3|4\x00\x00"
        self.assertEqual(ku.decode_podata(text, MEMBERS), {1: "00010", 2: "5.5", 3: "1", 4: "20261205"})
        values = ku.po_values(MEMBERS, ku.decode_podata(text, MEMBERS))
        self.assertEqual([v["value"] for v in values], ["00010", "5.5", "1", "2026-12-05"])

    def test_decode_without_ids_and_blanks(self):
        stored = ku.decode_podata(" |0| | \x00\x00", MEMBERS)
        self.assertEqual(stored, {1: " ", 2: "0", 3: " ", 4: " "})
        self.assertEqual([v["value"] for v in ku.po_values(MEMBERS, stored)], ["", "0", "", ""])
        self.assertEqual(ku.decode_podata("", MEMBERS), {})
        self.assertEqual(ku.decode_podata("a|b\x001|T|x|y\x00", MEMBERS), {1: "a", 2: "b"})
        self.assertEqual(ku.po_values(MEMBERS[1:2], {})[0]["value"], "0")


class SelectionTests(unittest.TestCase):
    NS = ('xmlns="http://peoplesoft.com/e1/metadata/v1.0" '
          'xmlns:et="http://peoplesoft.com/e1/metadata/v1.0/erptypes"')

    def node(self, subject, predicate, attrs=""):
        return (f"<CRE_NODE {attrs}><zSubject><DSOBJBSTableColumn><et:Dbref szTable=\"F55DEMO1\" "
                f"szDict=\"{subject}\"/></DSOBJBSTableColumn></zSubject><zPredicate>{predicate}</zPredicate>"
                "</CRE_NODE>")

    def select(self, *nodes):
        return (f"<RDASPEC {self.NS}><RDARecord><RDASelect SectionID=\"1\"><CRE_HEADER>{''.join(nodes)}"
                "</CRE_HEADER></RDASelect></RDARecord></RDASPEC>").encode()

    def lit(self, *values):
        return "".join(f"<DSOBJLiteral><DSOBJLiteralItem><LiteralString>{v}</LiteralString></DSOBJLiteralItem>"
                       "</DSOBJLiteral>" for v in values)

    def test_operators_and_operands(self):
        xml = self.select(
            self.node("CO", self.lit("00001"), 'logicOp="OR"'),
            self.node("CO", '<DSOBJMember szTmplName="T55DEMO1" idItem="1"/>', 'eCompType="GR_OR_EQ"'),
            self.node("STYL", "<DSOBJLiteralList>" + self.lit("IS", "BS") + "</DSOBJLiteralList>",
                      'eCompType="IN_LIST"'),
            self.node("UPMJ", '<DSOBJSpecialValue nType="6"/>', 'eCompType="NOT_EQ"'),
            self.node("AN8", '<DSOBJReportVariable idSection="3" idVariable="12"/>', 'eCompType="LE"'),
            self.node("MCU", self.lit("!        3533!"), 'eCompType="EQ_OR_EMPTY"'))
        self.assertEqual(ku.selection_text(xml), [
            'BC F55DEMO1.CO = "00001" Or',
            "BC F55DEMO1.CO >= PO T55DEMO1 item 1 And",
            'BC F55DEMO1.STYL in "IS", "BS" And',
            "BC F55DEMO1.UPMJ != <Null Date> And",
            "BC F55DEMO1.AN8 < RV section 3 variable 12 And",
            'BC F55DEMO1.MCU = or blank "!        3533!"'])

    def test_empty_and_bad(self):
        self.assertEqual(ku.selection_text(b'<RDASelect SelectionFlag="false" SectionID="2"><CRE_HEADER/></RDASelect>'),
                         [])
        self.assertIsNone(ku.selection_text(b"<not xml"))


class VersionsToolTests(DevCase):
    def test_list(self):
        res = self.run_tool("jde_versions", object="R55DEMO1")
        self.assertEqual(res["count"], 3)
        self.assertEqual(res["versions"][0], {"version": "V55DEMO1", "title": "Demo version one", "user": "DEMO",
                                              "changed": "2026-11-30", "po_template": "T55DEMO1"})
        self.assertNotIn("notes", res)

    def test_po_values(self):
        res = self.run_tool("jde_versions", object="R55DEMO1", versions=["V55DEMO1", "v55demo3"], po=True)
        self.assertEqual([v["version"] for v in res["versions"]], ["V55DEMO1", "V55DEMO3"])
        po = res["versions"][0]["processing_options"]
        self.assertEqual(po["template"], "T55DEMO1")
        self.assertEqual([(v["name"], v["type"], v["value"]) for v in po["values"]],
                         [("szCompany", "String", "00010"), ("mnAmount", "Math Numeric", "5.5"),
                          ("cMode", "Character", "1"), ("jdAsOf", "Date", "2026-12-05")])
        self.assertEqual(res["versions"][1]["processing_options"], {"template": None, "values": []})

    def test_interactive_version_without_ids(self):
        res = self.run_tool("jde_versions", object="P55DEMO1", po=True, data_selection=True)
        values = res["versions"][0]["processing_options"]["values"]
        self.assertEqual([v["value"] for v in values], ["00020", "1", "", "2026-01-01"])
        self.assertIn("data selection applies to batch versions (reports) only", res["notes"])
        self.assertNotIn("data_selection", res["versions"][0])

    def test_data_selection(self):
        res = self.run_tool("jde_versions", object="R55DEMO1", data_selection=True)
        self.assertEqual(res["data_selection_source"], "Central Objects - DV920")
        one, two = res["versions"][0], res["versions"][1]
        self.assertEqual(one["data_selection"], [{"section": "1", "source": "template", "criteria": [
            'BC F55DEMO1.CO = "00001" Or', "BC F55DEMO1.CO >= PO T55DEMO1 item 1"]}])
        self.assertEqual(two["data_selection"], [{"section": "1", "source": "version",
                                                  "criteria": ['BC F55DEMO1.STYL in "IS", "BS"']}])
        self.assertNotIn("processing_options", one)
        template_reads = [c for c in self.backend.ports["tables"].calls if c[2].get("VERS") == "+"]
        self.assertEqual(len(template_reads), 1)

    def test_errors(self):
        with self.assertRaisesRegex(OpError, "bad version"):
            self.run_tool("jde_versions", object="R55DEMO1", versions=["V1;X"])
        self.assertEqual(self.run_tool("jde_versions", object="R55NOPE")["count"], 0)
        self.allowed = []
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "not allowed by the local policy"):
            self.run_tool("jde_versions", object="R55DEMO1", data_selection=True)

    def test_detail_limit(self):
        rows = self.backend._db["tables"]["F983051"]["rows"]
        rows += [{"PID": "R55DEMO1", "VERS": f"V55X{i:04d}", "JD": "x", "USER": "DEMO", "VED": "2026-12-01",
                  "DSTNM": ""} for i in range(25)]
        res = self.run_tool("jde_versions", object="R55DEMO1", po=True)
        self.assertEqual(res["count"], 28)
        self.assertEqual(sum("processing_options" in v for v in res["versions"]), 20)
        self.assertIn("name the versions", res["notes"][0])
        self.assertEqual(res["versions"][5]["processing_options"]["note"], "version not found in F983051")


if __name__ == "__main__":
    unittest.main()
