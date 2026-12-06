import base64
import hashlib
import io
import json
import unittest
import zipfile
import zlib

from tests.test_dev_support import DevCase, make_par, raw_deflate

from jde_runner.context import OpError
from jde_runner.kernel import specs_export as sx


def unzip(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: (z.read(i.filename), i.comment) for i in z.infolist()}


class PureTests(unittest.TestCase):
    def test_inflate_forms(self):
        xml = b"<x>spec</x>"
        self.assertEqual(sx.inflate(raw_deflate(xml)), xml)
        self.assertEqual(sx.inflate(zlib.compress(xml)), xml)
        self.assertEqual(sx.inflate(b"  <plain/>"), b"  <plain/>")
        self.assertEqual(sx.inflate(b"\x00\x01garbage"), b"")
        self.assertEqual(sx.inflate(b""), b"")

    def test_row_xml(self):
        x = sx.row_xml("F98711", {"OBNM": "F55DEMO1", "OBND": "CO", "DDID": "9", "UPMJ": "x", "MD": "a<b>&c\r\nd"})
        text = x.decode("utf-8")
        self.assertTrue(text.startswith("<?xml version='1.0' encoding='UTF-8'?><table name=\"F98711\"><row>"))
        self.assertIn('<col name="TDOBNM">F55DEMO1</col>', text)
        self.assertIn('<col name="TDMD">a&lt;b&gt;&amp;c&#13;\nd</col>', text)
        self.assertNotIn("DDID", text)
        self.assertNotIn("UPMJ", text)

    def test_export_type(self):
        self.assertEqual(sx.export_type("GT  "), "DSTR")
        self.assertEqual(sx.export_type("NER"), "BSFN")
        self.assertEqual(sx.export_type("ube"), "UBE")
        self.assertIsNone(sx.export_type(""))

    def test_safe_entry(self):
        self.assertEqual(sx.safe_entry("source\\b55demo1.c"), "source/b55demo1.c")
        self.assertEqual(sx.safe_entry("./a//b.h"), "a/b.h")
        self.assertIsNone(sx.safe_entry("../evil.h"))
        self.assertIsNone(sx.safe_entry("C:/x.h"))
        self.assertIsNone(sx.safe_entry("/"))

    def test_par_entries_skip_unsafe_and_bad_zip(self):
        par = make_par({"source/a.c": b"c", "../x": b"no", "include64/a.h": b"h", "specs.zip": b"z"})
        self.assertEqual(sorted(sx.par_entries(par)), ["include64/a.h", "source/a.c", "specs.zip"])
        self.assertEqual(sorted(sx.source_entries(par)), ["include64/a.h", "source/a.c"])
        with self.assertRaises(sx.ExportError):
            sx.par_entries(b"not a zip")

    def test_write_par_is_deterministic(self):
        files = {"B/x.xml": (b"<x/>", b"2"), "A/y.xml": (b"<y/>", b"")}
        info = {"object": "R55DEMO1", "type": "UBE"}
        one, two = sx.write_par(files, info), sx.write_par(dict(reversed(list(files.items()))), info)
        self.assertEqual(one, two)
        outer = unzip(one)
        self.assertEqual(list(outer), ["specs.zip", "export.json", "manifest.xml"])
        inner = unzip(outer["specs.zip"][0])
        self.assertEqual(list(inner), ["A/y.xml", "B/x.xml"])
        self.assertEqual(inner["B/x.xml"], (b"<x/>", b"2"))
        manifest = outer["manifest.xml"][0].decode("utf-16")
        self.assertIn("id='R55DEMO1' type='UBE'", manifest)

    def test_central_datasource(self):
        self.assertEqual(sx.central_datasource("dv920"), "Central Objects - DV920")
        self.assertEqual(sx.central_datasource("PY920", "CO {pathcode}"), "CO PY920")
        with self.assertRaises(sx.ExportError):
            sx.central_datasource("DV 920")


class ExportToolTests(DevCase):
    def export(self, obj, **kw):
        res = self.run_tool("jde_spec_export", object=obj, **kw)
        data = base64.b64decode(res["par_b64"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), res["sha256"])
        self.assertEqual(len(data), res["size"])
        outer = unzip(data)
        return res, outer, unzip(outer["specs.zip"][0])

    def test_ube(self):
        res, outer, inner = self.export("r55demo1")
        self.assertEqual((res["object"], res["type"], res["pathcode"], res["datasource"]),
                         ("R55DEMO1", "UBE", "DV920", "Central Objects - DV920"))
        self.assertIn("RDASPEC/R55DEMO1.+.1.0.0.0.0.xml", inner)
        self.assertIn("RDASPEC/R55DEMO1.+.7.1.0.0.0.xml", inner)
        self.assertFalse(any(".V55DEMO2." in n for n in inner))
        self.assertIn("RDATEXT/R55DEMO1.+.3.  .xml", inner)
        self.assertIn("RDATEXT/R55DEMO1.+.3.F .xml", inner)
        self.assertIn("DSTMPL/R55DEMO1.xml", inner)
        self.assertIn("GBRLINK/2.R55DEMO1.+.0.1.9.xml", inner)
        self.assertEqual(inner["GBRSPEC/EV-R55DEMO1-01.xml"], (b"<GBRSPEC>three lines</GBRSPEC>", b"3"))
        self.assertEqual(inner["RDATEXT/R55DEMO1.+.3.F .xml"][0], b"<RDATEXT>Demo F</RDATEXT>")
        self.assertEqual(res["warnings"], ["GBRSPEC EV-MISSING: linked but not found in F98741"])
        self.assertEqual(res["counts"]["RDASPEC"], 3)
        info = json.loads(outer["export.json"][0])
        self.assertEqual(info["files"], res["counts"])
        self.assertEqual(sorted(inner), res["files"])

    def test_ube_versions(self):
        res, _, inner = self.export("R55DEMO1", versions=True)
        self.assertIn("RDASPEC/R55DEMO1.V55DEMO2.3.1.4.0.0.xml", inner)
        self.assertEqual(res["counts"]["RDASPEC"], 5)

    def test_appl(self):
        res, _, inner = self.export("P55DEMO1")
        self.assertEqual(res["type"], "APPL")
        for name in ("FDASPEC/P55DEMO1.1.W55DEMO1A.0.0.0.xml", "FDASPEC/P55DEMO1.0..0.0.0.xml",
                     "FDATEXT/P55DEMO1.1.  .xml", "SVRHDR/P55DEMO1.xml", "SVRDTL/P55DEMO1.W55DEMO1A.xml",
                     "DSTMPL/W55DEMO1A.xml", "GBRLINK/1.P55DEMO1..W55DEMO1A.0.4.xml"):
            self.assertIn(name, inner)

    def test_table(self):
        _, _, inner = self.export("F55DEMO1")
        self.assertEqual(sorted(inner), ["DDCLMN/F55DEMO1.CO.xml", "DDCLMN/F55DEMO1.STYL.xml", "DDKEYD/F55DEMO1.1.CO.xml",
                                         "DDKEYH/F55DEMO1.1.xml", "DDTABL/F55DEMO1.xml"])
        text = inner["DDTABL/F55DEMO1.xml"][0].decode()
        self.assertIn('<col name="THMD">Demo &lt;table&gt; &amp; more</col>', text)
        self.assertNotIn("TBID", text)

    def test_view_dstr_gt(self):
        _, _, inner = self.export("V55DEMO1")
        self.assertEqual(list(inner), ["BUSVIEW/V55DEMO1.xml"])
        _, _, inner = self.export("D55DEMO1")
        self.assertEqual(sorted(inner), ["DSTMPL/D55DEMO1.xml", "POTEXT/D55DEMO1.1.1.1..xml"])
        self.assertIn("Company&#13;", inner["POTEXT/D55DEMO1.1.1.1..xml"][0].decode())
        with self.assertRaisesRegex(OpError, "no DSTR specs"):
            self.run_tool("jde_spec_export", object="T55DEMO1")

    def test_bsfn_with_source(self):
        par = make_par({"source64/b55demo1.c": b"/* c */", "include64/b55demo1.h": b"/* h */",
                        "specs.zip": make_par({}), "F9860.xml": b"<x/>"})
        db = self.backend.ports["tables"].db["Central Objects - DV920"]
        db["F98780R"] = [
            {"OMWOBJID": "B55DEMO1", "RLS": "E910", "JDEVERS": "", "USER": "OLD", "UTIME": "", "OMRBLOB": b"x"},
            {"OMWOBJID": "B55DEMO1", "RLS": "E920", "JDEVERS": "", "USER": "DEMO",
             "UTIME": "2026-12-01T10:00:00Z", "OMRBLOB": par}]
        res, outer, inner = self.export("B55DEMO1")
        self.assertEqual(list(inner), ["BUSFUNC/ValidateDemoCode.xml"])
        self.assertEqual(outer["source64/b55demo1.c"][0], b"/* c */")
        self.assertEqual(res["source"]["repository_user"], "DEMO")
        self.assertIn("include64/b55demo1.h", res["files"])

    def test_ner_has_rule_from_f9862(self):
        res, outer, inner = self.export("N55DEMO1")
        self.assertEqual(inner["BUSFUNC/DemoNamedRule.xml"][0], b'<BUSFUNC Name="DemoNamedRule"/>')
        self.assertEqual(inner["GBRSPEC/EV-N55DEMO1-01.xml"], (b"<GBRSPEC>named rule</GBRSPEC>", b"5"))
        self.assertIn("note", res["source"])

    def test_pathcode_type_and_policy(self):
        with self.assertRaisesRegex(OpError, "no BSFN specs in 'Central Objects - PY920'"):
            self.run_tool("jde_spec_export", object="B55DEMO1", pathcode="py920")
        with self.assertRaisesRegex(OpError, "is a MENU"):
            self.run_tool("jde_spec_export", object="M55DEMO1")
        with self.assertRaisesRegex(OpError, "not in the object librarian"):
            self.run_tool("jde_spec_export", object="F55NOPE")
        res, _, inner = self.export("F55DEMO1", type="TBLE")
        self.assertEqual(res["type"], "TBLE")
        with self.assertRaisesRegex(OpError, "bad path code"):
            self.run_tool("jde_spec_export", object="F55DEMO1", pathcode="DV-920")
        with self.assertRaisesRegex(OpError, "bad object"):
            self.run_tool("jde_spec_export", object="F55/../X")
        self.allowed = ["Business Data - *"]
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "not allowed by the local policy"):
            self.run_tool("jde_spec_export", object="F55DEMO1")

    def test_custom_central_datasource_pattern(self):
        self.ctx = self.context(dev={"central_datasource": "Central Objects - {pathcode}"})
        res = self.run_tool("jde_spec_export", object="V55DEMO1")
        self.assertEqual(res["datasource"], "Central Objects - DV920")


class CentralGetTests(DevCase):
    def test_get(self):
        specs = make_par({"BUSFUNC/ValidateDemoCode.xml": b"<x/>"})
        par = make_par({"manifest.xml": b"m", "specs.zip": specs, "source/b55demo1.c": b"c",
                        "include/b55demo1.h": b"h"})
        self.backend.ports["tables"].db["Central Objects - DV920"]["F98780R"] = [
            {"OMWOBJID": "B55DEMO1", "RLS": "E920", "JDEVERS": "", "USER": "DEMO", "UTIME": "2026-12-01T10:00:00Z",
             "OMRBLOB": par}]
        res = self.run_tool("jde_central_get", object="B55DEMO1", type="BSFN")
        self.assertEqual(base64.b64decode(res["par_b64"]), par)
        self.assertEqual(res["sha256"], hashlib.sha256(par).hexdigest())
        self.assertEqual(res["source"], ["include/b55demo1.h", "source/b55demo1.c"])
        self.assertIn("specs.zip/BUSFUNC/ValidateDemoCode.xml", res["files"])
        self.assertEqual((res["repository_user"], res["release"], res["type"]), ("DEMO", "E920", "BSFN"))

    def test_release_from_profile_and_missing(self):
        self.backend.ports["tables"].db["Central Objects - DV920"]["F98780R"] = [
            {"OMWOBJID": "R55DEMO1", "RLS": "E910", "JDEVERS": "", "USER": "DEMO", "UTIME": "", "OMRBLOB": b"PK"},
            {"OMWOBJID": "R55DEMO1", "RLS": "E920", "JDEVERS": "V55DEMO1", "USER": "DEMO", "UTIME": "",
             "OMRBLOB": b"PK"}]
        with self.assertRaisesRegex(OpError, "no checked-in PAR"):
            self.run_tool("jde_central_get", object="R55DEMO1")
        self.ctx = self.context(omw={"release": "E910"})
        self.backend.ports["tables"].db["Central Objects - DV920"]["F98780R"] = [
            {"OMWOBJID": "R55DEMO1", "RLS": "E910", "JDEVERS": "", "USER": "DEMO", "UTIME": "",
             "OMRBLOB": make_par({"specs.zip": make_par({})})}]
        self.assertEqual(self.run_tool("jde_central_get", object="R55DEMO1")["release"], "E910")


if __name__ == "__main__":
    unittest.main()
