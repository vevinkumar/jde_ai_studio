import base64
import copy
import io
import re
import unittest
import zipfile

from tests.helpers import REPORT_DEF, fixture_specs
from jdekit import api
from jdekit.errors import BuildError
from jdekit.par import Entry, er_line_count, zip_bytes


def specs_of(par: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(zipfile.ZipFile(io.BytesIO(par)).read("specs.zip")))


def b64(par: bytes) -> str:
    return base64.b64encode(par).decode()


class NewReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.specs = fixture_specs()
        cls.res = api.build("ube", copy.deepcopy(REPORT_DEF), cls.specs)

    def test_layout(self):
        res = self.res
        self.assertEqual((res.object, res.omw_type), ("R55DEMO1", "UBE"))
        o = zipfile.ZipFile(io.BytesIO(res.par))
        self.assertEqual(o.namelist(), ["specs.zip", "F9860.xml", "F9861.xml", "manifest.xml"])
        man = o.read("manifest.xml").decode("utf-16")
        self.assertIn("name='UBE_R55DEMO1_'", man)
        self.assertTrue(man.endswith("</manifest>"))
        f9860 = o.read("F9860.xml").decode()
        self.assertIn('<col name="SIFUNO">UBE </col><col name="SIFUNU">161</col>', f9860)
        self.assertIn('<col name="SIMID1">T55DEMO9  </col>', f9860)
        i = specs_of(res.par)
        names = i.namelist()
        self.assertTrue(names[0].startswith("GBRSPEC/"))
        for n in names:
            if n.startswith("GBRSPEC/"):
                self.assertEqual(i.getinfo(n).comment, er_line_count(i.read(n)))
            else:
                self.assertEqual(i.getinfo(n).comment, b"")
        rep = i.read("RDASPEC/R55DEMO1.+.1.0.0.0.0.xml").decode()
        self.assertIn('POTemplate="T55DEMO9" DSName="R55DEMO1"', rep)
        self.assertIn("RDATEXT/R55DEMO1.+.1.  .xml", names)
        sel = i.read("RDASPEC/R55DEMO1.+.7.1.0.0.0.xml").decode()
        self.assertIn('<CRE_NODE logicOp="OR" idEVDT="String">', sel)
        self.assertIn('<DSOBJMember szTmplName="T55DEMO9" idItem="1"/>', sel)
        brk = i.read("RDASPEC/R55DEMO1.+.6.1.2.0.0.xml").decode()
        self.assertIn('SortOrder="A" PropertyFlags="1"', brk)
        footer = i.read("RDASPEC/R55DEMO1.+.2.3.0.0.0.xml").decode()
        self.assertIn('SectionType="GROUP"', footer)
        self.assertIn('PropertyFlags="3"', footer)
        self.assertIn('ParentSectionID="1" TriggerSectionID="1" TriggerObjectID="1"', footer)
        total = i.read("RDASPEC/R55DEMO1.+.3.3.2.0.0.xml").decode()
        self.assertIn('TotalType="CNT" SourceSectionID="1" SourceObjectID="3"', total)
        self.assertIn('szDict="CNTF"', total)
        self.assertIn('TotalType="CNT"', i.read("RDASPEC/R55DEMO1.+.3.1.2.0.0.xml").decode())   # source column
        ds = i.read("DSTMPL/R55DEMO1.xml").decode()
        self.assertIn('TemplateType="RDA"', ds)
        self.assertIn('LengthInVersData="12"', ds)

    def test_validate_and_describe(self):
        v = api.validate(self.res.par, self.specs)
        self.assertTrue(v["ok"], v["errors"])
        self.assertEqual(v["warnings"], [])
        d = api.describe(self.res.par)
        self.assertEqual(d["type"], "UBE")
        self.assertEqual([s["id"] for s in d["sections"]], [2, 1, 3, 4])
        evs = {(e["owner"], e["event"]) for e in d["events"]}
        self.assertIn(("S1 'Business Units'", "do_section"), evs)
        self.assertIn(("Report", "variables"), evs)
        self.assertIn("F0010.FetchSingle(1) BC F0006.CO = CO, VA rpt_szName_NAME <- NAME", d["event_rules"])
        self.assertIn("RI szCompany_CO", d["event_rules"])

    def test_errors(self):
        def bad(change):
            d = copy.deepcopy(REPORT_DEF)
            change(d)
            with self.assertRaises(BuildError):
                api.build("ube", d, self.specs)
        bad(lambda d: d.update(description="x" * 31))
        bad(lambda d: d["sections"][0]["events"].update(initialize_page_header=["Stop Batch Processing"]))
        bad(lambda d: d["sections"][0]["level_breaks"][0].update(on="MCU"))    # MCU sort key is not a break
        bad(lambda d: d["sections"][0].update(data_selection="VA rpt_mnRows_MATH01 = \"1\""))
        bad(lambda d: d["variables"].append({"name": "x_bad", "dd": "MATH01"}))
        bad(lambda d: d["sections"][0]["columns"].append({"table": "F0006", "dd": "NOPE"}))
        bad(lambda d: d.update(po_template="T55NONE"))

    def test_more_section_kinds(self):
        d = {"name": "R55DEMO3", "description": "More",
             "variables": [{"name": "rpt_mnRows_MATH01", "dd": "MATH01"}],
             "sections": [{"title": "Companies", "view": "V0006A", "columns": [{"table": "F0006", "dd": "CO"}],
                           "sort": [["F0006", "CO"]]},
                          {"title": "Units", "view": "V0006A", "columns": [{"table": "F0006", "dd": "MCU"},
                                                                         {"dd": "MATH01"}],
                           "join": {"parent": 1, "on": [["F0006.CO", "F0006.CO"]]},
                           "output": {"table": "F55DEMO1", "map": [["MCU", "BC F0006.MCU"], ["AMT", "RV MATH01"]]},
                           "events": {"do_section": ["Do Custom Section(RS Detail)"]}},
                          {"type": "TABULAR", "title": "Tab", "view": "V0006A",
                           "columns": [{"table": "F0006", "dd": "CO"}, {"table": "F0006", "dd": "AN8"}],
                           "sort": [["F0006", "CO", "break"]]}],
             "report_header": {"title": "Head", "objects": [{"runtime": "SYSTEMDATE"}],
                               "events": {"initialize_report_header": ["VA rpt_mnRows_MATH01 = \"0\""]}},
             "page_footer": {"title": "Foot", "objects": [{"runtime": "PAGENUMBER"}, {"runtime": "TOTAL_PAGES"}]},
             "conditional_sections": [{"title": "Detail", "objects": [{"rv": "Rows", "dd": "MATH01",
                                                                       "datatype": "MathNumeric", "length": 15}],
                                       "events": {"do_section": ["RV MATH01 = VA rpt_mnRows_MATH01"]}}]}
        res = api.build("ube", d, self.specs)
        v = api.validate(res.par, self.specs)
        self.assertTrue(v["ok"], v["errors"])
        i = specs_of(res.par)
        self.assertIn('<RDADest SectionID="3" TableName="F55DEMO1"/>', i.read("RDASPEC/R55DEMO3.+.8.3.1.0.0.xml").decode())
        self.assertIn('Derived="true"', i.read("RDASPEC/R55DEMO3.+.9.3.1.0.2.xml").decode())
        join = i.read("RDASPEC/R55DEMO3.+.2.3.0.0.0.xml").decode()
        self.assertIn('ParentSectionID="1"', join)
        self.assertNotIn("TriggerSectionID", join)
        self.assertIn('TabularPropertyFlags="1" SectionType="TABULAR"', i.read("RDASPEC/R55DEMO3.+.2.4.0.0.0.xml").decode())
        cond = [n for n in i.namelist() if n.startswith("RDASPEC/R55DEMO3.+.2.")]
        styles = [re.search(r'StyleFlags="(\d)"', i.read(n).decode()).group(1) for n in cond]
        self.assertIn("1", styles)


class PatchCloneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.specs = fixture_specs()
        cls.src = api.build("ube", copy.deepcopy(REPORT_DEF), cls.specs).par

    def test_patch(self):
        d = {"source_par_b64": b64(self.src), "texts": {"4": "R55DEMO1X"},
             "variables": [{"name": "rpt_mnOk_MATH01", "dd": "MATH01"}],
             "columns": [{"section": 1, "table": "F0006", "dd": "STYL"}, {"section": 1, "dd": "EV01"}],
             "er": [{"section": 1, "event": "do_section", "match": "VA rpt_mnRows_MATH01 = [VA rpt_mnRows_MATH01]+1",
                     "er": ["If SV File_IO_Status = CO SUCCESS", "<<statement>>", "End If"]},
                    {"section": 1, "event": "do_section", "match": "Hide Object(RC MCU)", "delete": True},
                    {"section": 1, "event": "do_section", "prepend": ["// first"]},
                    {"section": 1, "event": "end_section", "er": ["VA rpt_mnOk_MATH01 = VA rpt_mnRows_MATH01",
                                                                  "Hide RV EV01"]}]}
        res = api.build("ube_patch", d, self.specs)
        v = api.validate(res.par, self.specs, self.src)
        self.assertTrue(v["ok"], v["errors"])
        si, pi = specs_of(self.src), specs_of(res.par)
        same = [n for n in si.namelist() if n in pi.namelist() and si.read(n) == pi.read(n)]
        self.assertGreater(len(same), 40)
        for n in same:
            self.assertEqual(si.getinfo(n).date_time, pi.getinfo(n).date_time)
        txt = api.diff(self.src, res.par)
        self.assertIn("+If SV File_IO_Status is equal to CO SUCCESS", txt)
        self.assertIn("-Hide Object(RC MCU)", txt)
        self.assertIn("+// first", txt)
        self.assertIn("'R55DEMO1' -> 'R55DEMO1X'", txt)
        self.assertIn("@NextTextID: '33' -> '41'", txt)
        self.assertIn("variable rpt_mnOk_MATH01", " ".join(res.summary))
        zo = zipfile.ZipFile(io.BytesIO(res.par))
        self.assertEqual(zo.read("F9860.xml"), zipfile.ZipFile(io.BytesIO(self.src)).read("F9860.xml"))

    def test_patch_errors(self):
        base = {"source_par_b64": b64(self.src)}
        for er_edit in ({"section": 1, "event": "do_section", "match": "nothing like this", "delete": True},
                        {"section": 1, "event": "do_section", "er": ["Stop Batch Processing"]},
                        {"section": 9, "event": "do_section", "append": ["Stop Batch Processing"]},
                        {"section": 1, "event": "nope", "append": []}):
            with self.assertRaises(BuildError):
                api.build("ube_patch", dict(base, er=[er_edit]), self.specs)
        with self.assertRaises(BuildError):
            api.build("ube_patch", dict(base, texts={"999": "x"}), self.specs)
        with self.assertRaises(BuildError):
            api.build("ube_patch", dict(base, source_par_sha256="00"), self.specs)

    def test_clone(self):
        res = api.build("ube_clone", {"source_par_b64": b64(self.src), "name": "R55DEMO2", "title": "Copy",
                                      "description": "Demo Copy"}, self.specs)
        self.assertEqual(res.warnings, [])
        v = api.validate(res.par, self.specs, self.src)
        self.assertTrue(v["ok"], v["errors"])
        i = specs_of(res.par)
        self.assertTrue(all("R55DEMO1" not in n for n in i.namelist()))
        self.assertIn("DSTMPL/R55DEMO2.xml", i.namelist())
        allx = b"".join(i.read(n) for n in i.namelist())
        self.assertNotIn(b"R55DEMO1", allx)
        old = {n.split("/")[1] for n in specs_of(self.src).namelist() if n.startswith("GBRSPEC/")}
        new = {n.split("/")[1] for n in i.namelist() if n.startswith("GBRSPEC/")}
        self.assertFalse(old & new)
        o = zipfile.ZipFile(io.BytesIO(res.par))
        self.assertIn("id='R55DEMO2'", o.read("manifest.xml").decode("utf-16"))
        self.assertIn('<col name="SIMD">Demo Copy', o.read("F9860.xml").decode())
        txt = api.diff(self.src, res.par)
        self.assertIn("'Demo Business Units' -> 'Copy'", txt)
        with self.assertRaises(BuildError):
            api.build("ube_clone", {"source_par_b64": b64(self.src), "name": "R55DEMO1"}, self.specs)


class ValidatorNegativeTests(unittest.TestCase):
    """Break a generated report in one way each and check the finding."""

    @classmethod
    def setUpClass(cls):
        cls.specs = fixture_specs()
        cls.src = api.build("ube", copy.deepcopy(REPORT_DEF), cls.specs).par
        cls.outer = zipfile.ZipFile(io.BytesIO(cls.src))
        inner = specs_of(cls.src)
        cls.base = [(zi.filename, inner.read(zi), zi.comment) for zi in inner.infolist()]
        cls.do = next(n for n, d, _ in cls.base if n.startswith("GBRSPEC/") and b"FETCH_SINGLE" in d)

    def make(self, specs, members=None):
        m = {n: self.outer.read(n) for n in self.outer.namelist()}
        m["specs.zip"] = zip_bytes([Entry(n, d, None, c) for n, d, c in specs])
        m.update(members or {})
        return zip_bytes([Entry(n, m[n]) for n in self.outer.namelist()])

    def edit(self, target, fn, recount=False):
        out = []
        for n, d, c in self.base:
            if n == target or (callable(target) and target(n)):
                d = fn(d)
                if d is None:
                    continue
                if recount:
                    c = er_line_count(d)
            out.append((n, d, c))
        return out

    @staticmethod
    def sub1(pat, rep):
        def f(d):
            new, k = re.subn(pat.encode(), rep.encode(), d, count=1)
            assert k == 1, pat
            return new
        return f

    def codes(self, par, ref=None):
        v = api.validate(par, self.specs, ref)
        return {("error", x["code"]) for x in v["errors"]} | {("warning", x["code"]) for x in v["warnings"]}

    def check(self, specs, expect, members=None, ref=None):
        got = self.codes(self.make(specs, members), ref)
        self.assertTrue(set(expect) <= got, f"expected {expect}, got {got}")

    def test_baseline(self):
        self.assertEqual(self.codes(self.make(self.base)), set())

    def test_cases(self):
        obj1 = next(d for n, d, _ in self.base if n.endswith(".3.1.1.0.0.xml"))
        oid1 = re.search(rb'ObjectID="(\d+)"', obj1).group(1).decode()
        self.check([(n, d, b"1" if n == self.do else c) for n, d, c in self.base], [("error", "zip-comment")])
        self.check(self.edit(self.do, self.sub1(r"<text>//[^<]*</text>", "<text>// " + "x" * 88 + "</text>")),
                   [("error", "er-comment")])
        self.check(self.edit(self.do, lambda d: None), [("error", "refs")])
        self.check(self.edit(lambda n: n.endswith(".2.1.0.0.0.xml"),
                             self.sub1(r'NextObjectID="\d+"', 'NextObjectID="2"')), [("error", "ids")])
        self.check(self.edit(lambda n: n.endswith(".1.0.0.0.0.xml"),
                             self.sub1(r'NextTextID="\d+"', 'NextTextID="5"')), [("error", "ids")])
        self.check(self.edit(self.do, self.sub1(r"<GBREndIf/>", ""), recount=True), [("error", "er-nesting")])
        self.check(self.edit(self.do, lambda d: re.sub(rb'(<DSOBJReportVariable idSection="1" idVariable=")\d+',
                                                       rb"\g<1>" + oid1.encode(), d)), [("warning", "refs")])
        self.check(self.edit(self.do, self.sub1(r'(copyWord="EQUAL"[^>]*>.*?<et:Dbref szTable="F0010" szDict=")CO',
                                                r"\g<1>NAME")), [("error", "table-io")])
        self.check(self.edit(self.do, self.sub1(r'<ERPARAM idItem="4"', '<ERPARAM idItem="9"')), [("error", "bsfn")])
        self.check(self.edit(lambda n: n.endswith(".3.1.2.0.0.xml"), self.sub1(r'ObjectID="\d+"', f'ObjectID="{oid1}"')),
                   [("error", "ids")])
        self.check(self.edit(self.do, lambda d: d.replace(b'idVariable="2" szDict="NAME" wStyle="4"',
                                                          b'idVariable="99" szDict="NAME" wStyle="4"')),
                   [("warning", "vars")])
        self.check(self.base, [("error", "manifest")],
                   {"manifest.xml": self.outer.read("manifest.xml").decode("utf-16").encode("utf-8")})

    def test_clone_with_same_keys(self):
        ren = lambda b: b.replace(b"R55DEMO1", b"R55DEMOX")  # noqa: E731
        specs = [(n.replace("R55DEMO1", "R55DEMOX"), ren(d), c) for n, d, c in self.base]
        members = {"manifest.xml": self.outer.read("manifest.xml").decode("utf-16").replace("R55DEMO1", "R55DEMOX")
                   .encode("utf-16"), "F9860.xml": ren(self.outer.read("F9860.xml")),
                   "F9861.xml": ren(self.outer.read("F9861.xml"))}
        self.check(specs, [("error", "clone")], members, ref=self.src)

    def test_not_a_par(self):
        v = api.validate(b"not a zip", self.specs)
        self.assertFalse(v["ok"])
        v = api.validate(zip_bytes([Entry("x.txt", b"x")]), None)
        self.assertEqual({e["code"] for e in v["errors"]}, {"members"})


if __name__ == "__main__":
    unittest.main()
