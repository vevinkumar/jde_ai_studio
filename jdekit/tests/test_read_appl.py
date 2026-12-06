"""describe() of application PARs (kind appl) and report PARs (kind ube)."""
import copy
import re
import unittest

from tests.helpers import REPORT_DEF, fixture_specs
from tests.test_appl_build import build as build_appl, demo
from jdekit import api
from jdekit.par import NS_ATTRS, XML_DECL, Entry, manifest_xml, zip_bytes


def _gbr(key: str, body: str) -> bytes:
    return f'{XML_DECL}<GBRSPEC szEventSpecKey="{key}" {NS_ATTRS}>{body}</GBRSPEC>'.encode()


def _link(form: str, event: int, key: str) -> bytes:
    return (f'{XML_DECL}<GBRLink ProductType="FDA" ApplicationID="P55DEMO9" FormOrSectionID="{form}" ObjectID="0" '
            f'EventID="{event}" EventSpecKey="{key}" {NS_ATTRS}/>').encode()


def _var(name: str, idv: int, dd: str) -> str:
    return (f'<GBRVAR szVariableName="{name}"><DSOBJVariable idVariable="{idv}" szDict="{dd}" wStyle="4" '
            f'dataType="String" size="10"/></GBRVAR>')


def two_form_app() -> bytes:
    """Two forms that both number their form variables from 1."""
    use = ('<GBREvent/><GBRASSIGN><ObjTo><DSOBJVariable idVariable="1" szDict="{dd}" wStyle="4"/></ObjTo><ObjFrom>'
           '<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>x</LiteralString></DSOBJLiteralItem>'
           '</DSOBJLiteral></ObjFrom></GBRASSIGN>')
    keys = {k: f"00000000-0000-0000-0000-00000000000{k}" for k in range(1, 5)}
    specs = {
        f"GBRSPEC/{keys[1]}.xml": _gbr(keys[1], _var("frm_First", 1, "MCU")),
        f"GBRSPEC/{keys[2]}.xml": _gbr(keys[2], use.format(dd="MCU")),
        f"GBRSPEC/{keys[3]}.xml": _gbr(keys[3], _var("frm_Second", 1, "DL01")),
        f"GBRSPEC/{keys[4]}.xml": _gbr(keys[4], use.format(dd="DL01")),
        "GBRLINK/a.xml": _link("W55DEMO9A", 65535, keys[1]), "GBRLINK/b.xml": _link("W55DEMO9A", 272, keys[2]),
        "GBRLINK/c.xml": _link("W55DEMO9B", 65535, keys[3]), "GBRLINK/d.xml": _link("W55DEMO9B", 272, keys[4]),
        "FDASPEC/P55DEMO9.2.W55DEMO9A.0.0.0.xml": (
            f'{XML_DECL}<FDA ApplicationName="P55DEMO9" {NS_ATTRS}><FDARecord><FDAForm FormName="W55DEMO9A" '
            f'FormType="FIND_BROWSE" BusinessViewName="V0006A" FormTitleId="1"/></FDARecord></FDA>').encode(),
        "FDATEXT/P55DEMO9.1.  .xml": f'{XML_DECL}<FDAText TextId="1" {NS_ATTRS}>Work With Things</FDAText>'.encode()}
    inner = zip_bytes([Entry(n, d) for n, d in specs.items()])
    row = b"<?xml version='1.0' encoding='UTF-8'?><table name=\"F9860\"><row><col name=\"SIOBNM\">P55DEMO9</col></row></table>"
    return zip_bytes([Entry("specs.zip", inner), Entry("F9860.xml", row), Entry("F9861.xml", row.replace(b"F9860", b"F9861")),
                      Entry("manifest.xml", manifest_xml("APPL", "P55DEMO9", "Things", ["specs.zip"]))])


class DescribeApplTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = api.describe(build_appl("appl", demo()).par)

    def test_forms_have_titles_and_views(self):
        forms = {f["form"]: f for f in self.d["forms"]}
        self.assertEqual(forms["W55DEMO1A"]["title"], "Work With Demo Rows")
        self.assertEqual(forms["W55DEMO1A"]["view"], "V55DEMO1")
        self.assertEqual(forms["W55DEMO1A"]["form_type"], "FIND_BROWSE")
        self.assertTrue(all(f["title"] for f in forms.values()), forms)
        self.assertIn("form W55DEMO1A 'Work With Demo Rows' view V55DEMO1: ", "\n".join(self.d["summary"]))

    def test_events_named_after_forms(self):
        owners = {e["owner"] for e in self.d["events"]}
        self.assertIn("W55DEMO1A 'Work With Demo Rows'", owners)
        self.assertFalse([e["event"] for e in self.d["events"] if e["event"].startswith("event ")])
        self.assertIn("PO T55DEMO1#", self.d["event_rules"])

    def test_variables_of_own_form(self):
        declared: dict = {}
        for e in self.d["events"]:
            if e["event"] == "variables":
                form = e["owner"].split()[0]
                declared[form] = {m.group(1) for ln in e["lines"] for m in [re.match(r"Variable (\S+)", ln)] if m}
        for e in self.d["events"]:
            form = e["owner"].split()[0]
            for name in re.findall(r"\bVA ([A-Za-z]\w*)", "\n".join(e["lines"])):
                self.assertIn(name, declared.get(form, set()) | {n for ln in e["lines"]
                                                                  for n in re.findall(r"^\s*Variable (\S+)", ln)},
                              f"{e['owner']} :: {e['event']}")

    def test_forms_reusing_variable_ids(self):
        d = api.describe(two_form_app())
        by_form = {(e["owner"].split()[0], e["event"]): e["lines"] for e in d["events"]}
        self.assertEqual(by_form[("W55DEMO9A", "dialog_is_initialized")], ['VA frm_First = "x"'])
        self.assertEqual(by_form[("W55DEMO9B", "dialog_is_initialized")], ['VA frm_Second = "x"'])
        self.assertEqual(d["forms"][0]["title"], "Work With Things")
        self.assertEqual(d["forms"][0]["view"], "V0006A")


class DescribeUbeTests(unittest.TestCase):
    def test_report(self):
        d = api.describe(api.build("ube", copy.deepcopy(REPORT_DEF), fixture_specs()).par)
        owners = {(e["owner"], e["event"]) for e in d["events"]}
        self.assertIn(("S4 'Totals'", "do_section"), owners)
        self.assertIn("VA rpt_mnRows_MATH01 = [VA rpt_mnRows_MATH01]+1", d["event_rules"])
        self.assertIn("RV S4#2(Rows) = VA rpt_mnRows_MATH01", d["event_rules"])
        s1 = next(s for s in d["sections"] if s["id"] == 1)
        self.assertEqual((s1["title"], s1["view"]), ("Business Units", "V0006A"))
        self.assertEqual(s1["data_selection"], ['BC F0006.CO = "00001" Or', "BC F0006.CO = PO T55DEMO9#1"])


if __name__ == "__main__":
    unittest.main()
