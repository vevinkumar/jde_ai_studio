import io
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile

from tests.test_appl_build import b64, build, demo
from jdekit.builders.version import podata_text, po_date
from jdekit.errors import BuildError
from jdekit.par import NS

UBE = {"report": "R55DEMO1", "version": "VER0001", "from": "XJDE0001", "description": "Company 00001 only",
       "sections": [{"id": 1, "view": "V55DEMO1",
                     "data_selection": 'BC F55DEMO1.CO = "00001" Or BC F55DEMO1.CO = <Blank>',
                     "sort": [["F55DEMO1", "MCU", "break"], "F55DEMO1.DL01",
                              {"column": "F55DEMO1.CO", "order": "D"}]},
                    {"id": 2, "data_selection": ""}],
       "po_template": "T55DEMO1",
       "po": {"szDefaultCompany_CO": "00001", "4": "12/31/2026", "mnLimit_MATH01": "12.5"}}


def members(par: bytes) -> dict:
    z = zipfile.ZipFile(io.BytesIO(par))
    return {n: z.read(n) for n in z.namelist()}


def runner_keys(names, report, version):
    """The override keys the runner derives from the zip (RDASPEC records only)."""
    keys = set()
    for n in names:
        tok = n.split("/", 1)[1][:-4].split(".")
        assert len(tok) == 7 and tok[0] == report and tok[1] == version, n
        keys.add((int(tok[2]), int(tok[3])) if tok[2] in ("6", "7") else (1,))
    return sorted(keys)


class UbeVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = build("ube_version", json.loads(json.dumps(UBE)))
        cls.files = members(cls.res.par)

    def test_result(self):
        r = self.res
        self.assertEqual((r.kind, r.object, r.omw_type), ("ube_version", "R55DEMO1|VER0001", "UBEVER"))
        self.assertIn("from_version=R55DEMO1|XJDE0001", r.summary[-1])
        self.assertIn("jde_omw_version_specs", r.summary[-1])

    def test_records(self):
        rda = [n for n in self.files if n.startswith("RDASPEC/")]
        self.assertEqual(runner_keys(rda, "R55DEMO1", "VER0001"), [(6, 1), (7, 1), (7, 2)])
        sel = ET.fromstring(self.files["RDASPEC/R55DEMO1.VER0001.7.1.0.0.0.xml"])
        self.assertEqual((sel.get("Report"), sel.get("Version")), ("R55DEMO1", "VER0001"))
        rec = sel[0][0]
        self.assertEqual(rec.tag, f"{NS}RDASelect")
        nodes = list(rec.iter(f"{NS}CRE_NODE"))
        self.assertEqual([n.get("logicOp") for n in nodes], ["OR", None])
        self.assertEqual(rec.find(f"{NS}CRE_HEADER").get("szView"), "V55DEMO1")
        empty = ET.fromstring(self.files["RDASPEC/R55DEMO1.VER0001.7.2.0.0.0.xml"])[0][0]
        self.assertEqual(empty.get("SelectionFlag"), "false")
        head = ET.fromstring(self.files["RDASPEC/R55DEMO1.VER0001.6.1.1.0.0.xml"])[0][0]
        self.assertEqual(head.attrib, {"SectionID": "1", "ObjectID": "1"})
        keys = [ET.fromstring(self.files[f"RDASPEC/R55DEMO1.VER0001.6.1.{n}.0.0.xml"])[0][0] for n in (2, 3, 4)]
        self.assertEqual([(k.get("SortOrder"), k.get("PropertyFlags"), k.get("ParentObjectID")) for k in keys],
                         [("A", "1", "1"), ("A", None, "1"), ("D", None, "1")])

    def test_po_values(self):
        doc = json.loads(self.files["PODATA/R55DEMO1.VER0001.json"])
        self.assertEqual(doc["template"], "T55DEMO1")
        self.assertEqual(doc["podata"], "00001| |12.5|20261231\x001|T55DEMO1|1|2|3|4\x00\x00")
        self.assertEqual([i["set"] for i in doc["items"]], [True, False, True, True])
        self.assertEqual(podata_text("T1", [1, 2], {1: "a", 2: "0"}), "a|0\x001|T1|1|2\x00\x00")
        self.assertEqual(po_date("x", "2026-01-02"), "20260102")
        self.assertEqual(po_date("x", ""), " ")

    def test_source_par(self):
        """Sections and the template come from the report's PAR when it is given."""
        rpt = build("ube", {"name": "R55DEMO1", "description": "Demo report", "po_template": "T55DEMO1",
                            "sections": [{"title": "Rows", "view": "V55DEMO1",
                                          "columns": [{"table": "F55DEMO1", "dd": "MCU"}]}]})
        res = build("ube_version", {"report": "R55DEMO1", "version": "VER0002", "source_par_b64": b64(rpt.par),
                                    "sections": [{"id": 1, "data_selection": 'BC F55DEMO1.MCU = "M1"'}],
                                    "po": {"1": "00002"}})
        files = members(res.par)
        self.assertIn("RDASPEC/R55DEMO1.VER0002.7.1.0.0.0.xml", files)
        self.assertIn('szView="V55DEMO1"', files["RDASPEC/R55DEMO1.VER0002.7.1.0.0.0.xml"].decode())
        self.assertIn("PODATA/R55DEMO1.VER0002.json", files)
        with self.assertRaisesRegex(BuildError, "has no section 9"):
            build("ube_version", {"report": "R55DEMO1", "version": "VER0002", "source_par_b64": b64(rpt.par),
                                  "sections": [{"id": 9, "data_selection": ""}]})

    def test_errors(self):
        def fails(msg, **change):
            d = json.loads(json.dumps(UBE))
            d.update(change)
            with self.assertRaisesRegex(BuildError, msg):
                build("ube_version", d)
        fails("XJDE\\* / ZJDE\\*", version="XJDE0002")
        fails("1 to 10 letters", version="TOO-LONG-NAME")
        fails("must look like R55DEMO1", report="P55DEMO1")
        fails("has no column NOPE", sections=[{"id": 1, "view": "V55DEMO1", "data_selection": 'BC F55DEMO1.NOPE = "1"'}])
        fails("is not a column of V55DEMO2",
              sections=[{"id": 1, "view": "V55DEMO2", "data_selection": 'BC F55DEMO1.CO = "1"'}])
        fails("needs the section's business view", sections=[{"id": 1, "data_selection": 'BC F55DEMO1.CO = "1"'}])
        fails("each condition is BC", sections=[{"id": 1, "view": "V55DEMO1",
                                                 "data_selection": "BC F55DEMO1.CO = VA x"}])
        fails("unknown options", sections=[{"id": 1, "view": "V55DEMO1", "sort": [["F55DEMO1", "CO", "up"]]}])
        fails("given twice", sections=[{"id": 1, "sort": []}, {"id": 1, "sort": []}])
        fails("give data_selection and / or sort", sections=[{"id": 1}])
        fails("has no member 'nope'", po={"nope": "1"})
        fails("longer than 5", po={"szDefaultCompany_CO": "123456"})
        fails("longer than 1", po={"cSuppressAutoFind_EV01": "12"})
        fails("number expected", po={"mnLimit_MATH01": "abc"})
        fails("date expected", po={"jdAsOfDate_UPMJ": "31.12.2026"})
        fails("'\\|' is not allowed", po={"szDefaultCompany_CO": "a|b"})
        fails("need po_template", po_template=None)
        fails("nothing to install", sections=[], po=None)
        fails("not valid for a batch version", application="P55DEMO1")
        fails("description max 50", description="x" * 51)


class ApplVersionTests(unittest.TestCase):
    def test_build(self):
        res = build("appl_version", {"application": "P55DEMO1", "version": "VER0002", "from": "ZJDE0001",
                                     "po_template": "T55DEMO1",
                                     "po": {"cSuppressAutoFind_EV01": "1", "jdAsOfDate_UPMJ": "2026-12-31"}})
        self.assertEqual((res.kind, res.object, res.omw_type), ("appl_version", "P55DEMO1|VER0002", "APPLVER"))
        files = members(res.par)
        self.assertEqual(list(files), ["PODATA/P55DEMO1.VER0002.json"])
        doc = json.loads(files["PODATA/P55DEMO1.VER0002.json"])
        self.assertEqual(doc["podata"], " |1|0|20261231\x001|T55DEMO1|1|2|3|4\x00\x00")
        self.assertEqual((doc["object"], doc["version"]), ("P55DEMO1", "VER0002"))
        self.assertIn("po_template=T55DEMO1", res.summary[-1])

    def test_template_from_source_par(self):
        app = build("appl", demo())
        res = build("appl_version", {"application": "P55DEMO1", "version": "VER0003", "source_par_b64": b64(app.par),
                                     "po": {"szDefaultCompany_CO": "00002"}})
        doc = json.loads(members(res.par)["PODATA/P55DEMO1.VER0003.json"])
        self.assertEqual(doc["template"], "T55DEMO1")
        self.assertTrue(doc["podata"].startswith("00002| |0| \x00"))

    def test_errors(self):
        def fails(msg, d):
            with self.assertRaisesRegex(BuildError, msg):
                build("appl_version", d)
        fails("po_template is required", {"application": "P55DEMO1", "version": "VER0001", "po": {"1": "x"}})
        fails("not valid for an interactive version", {"application": "P55DEMO1", "version": "VER0001",
                                                       "po_template": "T55DEMO1", "sections": [{"id": 1}]})
        fails("ZJDE", {"application": "P55DEMO1", "version": "ZJDE0001", "po_template": "T55DEMO1"})
        fails("VERSION or OBJECT\\|VERSION", {"application": "P55DEMO1", "version": "VER0001", "from": "a|b|c",
                                              "po_template": "T55DEMO1"})
        fails("no processing option|no ds layout|no layout",
              {"application": "P55DEMO1", "version": "VER0001", "po_template": "T55NONE"})
        app = build("appl", demo())
        fails("not APPL P55DEMO2", {"application": "P55DEMO2", "version": "VER0001",
                                    "source_par_b64": b64(app.par)})


if __name__ == "__main__":
    unittest.main()
