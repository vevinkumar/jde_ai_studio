import re
import unittest
import xml.etree.ElementTree as ET

from tests.test_appl_build import b64, build, demo, spec_texts
from jdekit import api
from jdekit.errors import BuildError
from jdekit.par import get_col, read as read_par

GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def with_literal(d: dict) -> dict:
    """The demo application with a string literal naming the application (an audit program id)."""
    f = next(x for x in d["forms"] if x["name"] == "W55DEMO1D")
    f["object_events"]["Grid"]["add_grid_rec_to_db_before"].append('BC F55DEMO2.DL01 = "P55DEMO1"')
    return d


class ApplCloneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = build("appl", with_literal(demo())).par
        cls.res = build("appl_clone", {"source_par_b64": b64(cls.base), "name": "P55DEMO2",
                                       "description": "Demo Rows copy",
                                       "title": "Copied demo rows", "user": "DEMO"})
        cls.before = spec_texts(cls.base)
        cls.after = spec_texts(cls.res.par)

    def test_result(self):
        r = self.res
        self.assertEqual((r.kind, r.object, r.omw_type), ("appl_clone", "P55DEMO2", "APPL"))
        self.assertIn("W55DEMO1A->W55DEMO2A", r.summary[0])
        self.assertIn("1 string literals renamed", r.summary[0])
        self.assertIn("title texts replaced: 1", r.summary[0])
        self.assertEqual(r.warnings, [])

    def test_renamed_everywhere(self):
        self.assertEqual(len(self.after), len(self.before))
        for n, x in self.after.items():
            self.assertNotIn("P55DEMO1", n)
            self.assertNotRegex(n, r"[WS]55DEMO1[A-Z]")
            if not n.startswith("FDATEXT/"):
                self.assertNotRegex(x, r"(?<!\w)(P55DEMO1|[WS]55DEMO1[A-Z])(?!\w)", n)
        self.assertIn("FDASPEC/P55DEMO2.2.W55DEMO2A.0.0.0.xml", self.after)
        self.assertIn("FDASPEC/P55DEMO2.17.S55DEMO2A.0.0.0.xml", self.after)
        ds = ET.fromstring(self.after["DSTMPL/S55DEMO2A.xml"])
        self.assertEqual(ds.get("ShortTemplateName"), "SI S55DEMO2A")
        self.assertIn('SubFormProxyName="S55DEMO2A" SubFormProxyApp="P55DEMO2"', "".join(self.after.values()))
        rules = "".join(x for n, x in self.after.items() if n.startswith("GBRSPEC/"))
        self.assertIn("<LiteralString>P55DEMO2</LiteralString>", rules)
        self.assertIn('applicationName="P55DEMO2" tmplName="W55DEMO2B" formName="W55DEMO2B"', rules)
        self.assertIn('applicationName="P55DEMO9" tmplName="W55DEMO9A"', rules)     # other application kept
        self.assertIn('ProcessingOptionTemplate="T55DEMO1"', self.after["FDASPEC/P55DEMO2.1..0.0.0.xml"])
        texts = [ET.fromstring(x).text for n, x in self.after.items() if n.startswith("FDATEXT/")]
        self.assertIn("Copied demo rows", texts)

    def test_new_event_keys(self):
        old = {g for n in self.before for g in GUID.findall(n)}
        new = {g for n in self.after for g in GUID.findall(n)}
        self.assertEqual(len(old), len(new))
        self.assertFalse(old & new)
        for n, x in self.after.items():
            if n.startswith("GBRLINK/"):
                key = ET.fromstring(x).get("EventSpecKey")
                self.assertIn(f"GBRSPEC/{key}.xml", self.after)

    def test_outer_members(self):
        p = read_par(self.res.par)
        self.assertEqual(list(p.members), ["specs.zip", "F9860.xml", "F9861.xml", "F9865.xml", "manifest.xml"])
        self.assertEqual((p.object, p.type, p.description), ("P55DEMO2", "APPL", "Demo Rows copy"))
        self.assertIn("file='APPL_P55DEMO2_60_99.par'", p.manifest)
        self.assertIn("name='APPL_P55DEMO2_'", p.manifest)
        f9860 = p.text("F9860.xml")
        self.assertEqual(get_col(f9860, "SIOBNM"), "P55DEMO2")
        self.assertEqual(get_col(f9860, "SIMD"), "Demo Rows copy")
        self.assertEqual(get_col(p.text("F9861.xml"), "SIOBNM"), "P55DEMO2")
        rows = re.findall(r"<row>.*?</row>", p.text("F9865.xml"))
        self.assertEqual([get_col(r, "SWFMNM") for r in rows][:2], ["W55DEMO2A", "W55DEMO2B"])
        self.assertTrue(all(get_col(r, "SWOBNM") == "P55DEMO2" for r in rows))

    def test_describe_and_diff(self):
        d = api.describe(self.res.par)
        self.assertEqual(d["object"], "P55DEMO2")
        self.assertIn("Call Form(P55DEMO2, W55DEMO2B)", d["event_rules"])
        # the source and the clone have the same event rules apart from the names
        diff = api.diff(self.base, self.res.par)
        self.assertIn("P55DEMO1 (APPL) -> P55DEMO2 (APPL)", diff)

    def test_form_map(self):
        res = build("appl_clone", {"source_par_b64": b64(self.base), "name": "P55DEMO3",
                                   "forms": {"W55DEMO1A": "W55DEMO3Z"}})
        files = spec_texts(res.par)
        self.assertIn("FDASPEC/P55DEMO3.2.W55DEMO3Z.0.0.0.xml", files)
        self.assertIn("FDASPEC/P55DEMO3.2.W55DEMO3B.0.0.0.xml", files)

    def test_errors(self):
        def fails(msg, **kw):
            with self.assertRaisesRegex(BuildError, msg):
                build("appl_clone", {"source_par_b64": b64(self.base), **kw})
        fails("equals the source", name="P55DEMO1")
        fails("must look like P55DEMO2", name="R55DEMO2")
        fails("not a form of P55DEMO1", name="P55DEMO2", forms={"W99X": "W55DEMO2X"})
        fails("form names collide", name="P55DEMO2", forms={"W55DEMO1A": "W55DEMO2B"})
        fails("up to 9 characters", name="P55DEMO2", forms={"W55DEMO1A": "S55DEMO2A"})
        fails("description max 60", name="P55DEMO2", description="x" * 61)
        with self.assertRaisesRegex(BuildError, "source_par_b64 is required"):
            build("appl_clone", {"name": "P55DEMO2"})

    def test_form_not_named_after_application(self):
        res = build("appl", {"name": "P55DEMO4", "description": "Other names", "forms": [
            {"name": "W55OTHERA", "title": "Companies", "view": "V0010A", "columns": [{"table": "F0010", "dd": "CO"}]}]})
        with self.assertRaisesRegex(BuildError, "not named after P55DEMO4"):
            build("appl_clone", {"source_par_b64": b64(res.par), "name": "P55DEMO6"})
        ok = build("appl_clone", {"source_par_b64": b64(res.par), "name": "P55DEMO6",
                                  "forms": {"W55OTHERA": "W55DEMO6A"}})
        self.assertIn("FDASPEC/P55DEMO6.2.W55DEMO6A.0.0.0.xml", spec_texts(ok.par))


if __name__ == "__main__":
    unittest.main()
