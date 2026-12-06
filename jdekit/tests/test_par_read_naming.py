import datetime as dt
import io
import unittest
import xml.etree.ElementTree as ET
import zipfile

from tests.helpers import TABLE_DEF, fixture_specs
from jdekit import api, naming, par
from jdekit.errors import ParError
from jdekit.read import render_er


class ParTests(unittest.TestCase):
    def test_julian_and_columns(self):
        self.assertEqual(par.julian(dt.date(2026, 3, 4)), "126063")
        self.assertEqual(par.julian(dt.date(1999, 12, 31)), "099365")
        x = '<row><col name="SIOBNM">          </col><col name="SIUSER"></col></row>'
        x = par.set_col(x, "SIOBNM", "F55DEMO1")
        self.assertIn('<col name="SIOBNM">F55DEMO1  </col>', x)
        self.assertEqual(par.get_col(x, "SIOBNM"), "F55DEMO1")
        self.assertIn('<col name="SIUSER">A&amp;B</col>', par.set_col(x, "SIUSER", "A&B"))
        with self.assertRaises(ValueError):
            par.set_col(x, "SIOBNM", "X" * 11)
        with self.assertRaises(KeyError):
            par.set_col(x, "NOPE", "x")

    def test_f9860_templates_keep_widths(self):
        for kind in ("UBE", "TBLE", "BSVW", "DSTR", "BSFN"):
            x = par.f9860_template(kind)
            ET.fromstring(x.encode())
            self.assertEqual(len(par.get_col(x, "SIMD")) if par.get_col(x, "SIMD") else 0, 0)
            self.assertIn('<col name="SIMD">' + " " * 60 + "</col>", x)

    def test_manifest(self):
        m = par.manifest_xml("UBE", "R55DEMO1", "It's a test", ["specs.zip"], newline=False)
        self.assertTrue(m.startswith(b"\xff\xfe"))
        t = m.decode("utf-16")
        self.assertIn("description='It&apos;s a test'", t)
        self.assertEqual(par.manifest_object(t), ("R55DEMO1", "UBE", "It's a test"))

    def test_round_trip(self):
        res = api.build("table", TABLE_DEF, fixture_specs())
        p = par.read(res.par)
        self.assertEqual((p.object, p.type, p.description), ("F55DEMO1", "TBLE", "Demo Status"))
        again = par.read(p.rebuild())
        self.assertEqual(list(again.members), list(p.members))
        self.assertEqual(again.specs, p.specs)
        self.assertEqual(again.member_info["F9860.xml"][0], p.member_info["F9860.xml"][0])
        # replacing specs keeps other members byte-identical
        entries = par.spec_entries(p, dict(p.specs), set(), list(p.specs), (2026, 1, 1, 0, 0, 0))
        third = par.read(p.rebuild(entries))
        self.assertEqual(third.members["F9860.xml"], p.members["F9860.xml"])
        self.assertEqual(third.spec_info, p.spec_info)

    def test_specs_zip_comments_and_unsafe_names(self):
        z = par.specs_zip([("GBRSPEC/a.xml", "<GBRSPEC><GBREvent/><GBRCOMMENT/></GBRSPEC>"), ("RDATEXT/x.xml", "<a/>")],
                          (2026, 1, 1, 0, 0, 0))
        zi = zipfile.ZipFile(io.BytesIO(z))
        self.assertEqual(zi.getinfo("GBRSPEC/a.xml").comment, b"2")
        self.assertEqual(zi.getinfo("RDATEXT/x.xml").comment, b"")
        evil = par.zip_bytes([par.Entry("specs.zip", par.zip_bytes([par.Entry("../x.xml", b"<a/>"),
                                                                     par.Entry("GBRSPEC\\b.xml", b"<a/>")]))])
        self.assertEqual(list(par.read(evil).specs), ["GBRSPEC/b.xml"])
        with self.assertRaises(ParError):
            par.read(b"nope")


class ReadTests(unittest.TestCase):
    def test_render(self):
        xml = (f'<GBRSPEC {par.NS_ATTRS}><GBREvent/><GBROPTIONS bDisable="false"/>'
               '<GBRCRIT lpszCritDesc="If VA x is equal to &quot;1&quot;"/>'
               '<GBRASSIGN><ObjTo><DSOBJVariable idVariable="1" szDict="MATH01" wStyle="4"/></ObjTo><ObjFrom>'
               '<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>! !</LiteralString></DSOBJLiteralItem>'
               '</DSOBJLiteral></ObjFrom></GBRASSIGN><GBRElse/>'
               '<GBRASSIGN disabled="true"><ObjTo><DSOBJVariable idVariable="1"/></ObjTo><ObjFrom>'
               '<DSOBJSystemValue idValue="71" idEVDT="JDEDate"/></ObjFrom></GBRASSIGN><GBREndIf/></GBRSPEC>')
        lines = render_er(ET.fromstring(xml), {"var": {"1": "rpt_x"}})
        self.assertEqual(lines[0], 'If VA x is equal to "1"')
        self.assertEqual(lines[1], "    VA rpt_x = <Blank>")
        self.assertEqual(lines[2], "Else")
        self.assertTrue(lines[3].startswith("#     VA rpt_x = SL "))
        self.assertEqual(lines[4], "End If")

    def test_describe_table_and_diff(self):
        specs = fixture_specs()
        a = api.build("table", TABLE_DEF, specs).par
        d = api.describe(a)
        self.assertEqual(d["object"], "F55DEMO1")
        self.assertEqual(d["columns"][:2], ["MCU", "DL01"])
        self.assertIn("index 1 PrimaryKey (primary): MCU", d["summary"])
        b = api.build("table", dict(TABLE_DEF, columns=TABLE_DEF["columns"] + [{"dd": "PID"}]), specs).par
        txt = api.diff(a, b)
        self.assertIn("+ DDCLMN/*.PID.xml", txt)
        self.assertIn("Source and headers", txt)
        self.assertIn("0 removed", txt)
        self.assertEqual(api.diff(a, a).splitlines()[0], "F55DEMO1 (TBLE) -> F55DEMO1 (TBLE): 0 added, 0 removed, 0 changed")


class NamingTests(unittest.TestCase):
    def test_projects(self):
        self.assertEqual(naming.projects("prj100"), {"": "PRJ100_01", "N": "PRJ100_01N", "V": "PRJ100_01V",
                                                     "U": "PRJ100_01U"})
        self.assertEqual(naming.parse("PRJ100_02U"), {"base": "PRJ100", "seq": "02", "kind": "U"})
        self.assertIsNone(naming.parse("PRJ100"))
        self.assertIsNone(naming.parse("X" * 28 + "_01"))
        with self.assertRaises(ValueError):
            naming.project_name("bad name", 1, "")

    def test_check(self):
        self.assertEqual(naming.check("PRJ100_01", "UBE"), (True, ""))
        ok, msg = naming.check("PRJ100_01N", "UBEVER")
        self.assertFalse(ok)
        self.assertIn("PRJ100_01", msg)
        self.assertTrue(naming.check("LEGACY1", "UBE")[0])
        self.assertTrue(naming.check("PRJ100_01", "WHATEVER")[0])
        self.assertEqual(naming.plan("PRJ100", "03", ["orch", "APPLVER", "X"])["objects"],
                         {"ORCH": "PRJ100_03U", "APPLVER": "PRJ100_03N", "X": None})
        self.assertEqual(naming.version_type("P55DEMO1"), "APPLVER")
        self.assertEqual(naming.version_type("R55DEMO1"), "UBEVER")
        self.assertEqual(naming.next_sequence("PRJ100", ["PRJ100_01", "PRJ100_04N", "OTHER_09"]), "05")


if __name__ == "__main__":
    unittest.main()
