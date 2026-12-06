import ctypes as C
import unittest

from tests.test_dev_support import DEMO_HEADER, DevCase, make_par, set_numeric

from jde_runner.context import OpError
from jde_runner.kernel import bsfn as kb
from jde_runner.kernel.jdb import JDEDATE, MATH_NUMERIC


class HeaderTests(unittest.TestCase):
    def test_ds_body_matches_exact_name(self):
        body = kb.ds_body(DEMO_HEADER, "D55DEMO1")
        self.assertIn("szSystemCode", body)
        self.assertNotIn("szOther", body)
        self.assertIn("szOther", kb.ds_body(DEMO_HEADER, "D55DEMO1A"))
        self.assertIsNone(kb.ds_body(DEMO_HEADER, "D55DEMO9"))
        kernel_style = "struct tagDSD0000099 {\n  JCHAR cFlag;\n};"
        self.assertIn("cFlag", kb.ds_body(kernel_style, "D0000099"))

    def test_parse_members(self):
        members = kb.parse_members(kb.ds_body(DEMO_HEADER, "D55DEMO1"))
        self.assertEqual([m["name"] for m in members],
                         ["szSystemCode", "szUserDefinedCode", "cErrorCode", "mnAmount", "jdDate", "idCount",
                          "szDescription", "pReserved"])
        kinds = {m["name"]: m["kind"] for m in members}
        self.assertEqual(kinds["szSystemCode"], "String")
        self.assertEqual(kinds["cErrorCode"], "Character")
        self.assertEqual(kinds["mnAmount"], "Math Numeric")
        self.assertEqual(kinds["jdDate"], "Date")
        self.assertEqual(kinds["idCount"], "Integer")
        self.assertEqual(kinds["pReserved"], "Pointer")
        self.assertEqual(members[0]["c_type"], "JCHAR[5]")
        self.assertEqual(members[-1]["c_type"], "void*")

    def test_parse_members_refuses_unknown(self):
        with self.assertRaises(kb.BsfnError):
            kb.parse_members("  HUSER hUser;\n")
        with self.assertRaises(kb.BsfnError):
            kb.parse_members("  MATH_NUMERIC mnX[3];\n")
        with self.assertRaises(kb.BsfnError):
            kb.parse_members("  JCHAR szX[LEN];\n")
        with self.assertRaises(kb.BsfnError):
            kb.parse_members("  /* nothing */\n")

    def test_struct_layout_is_natural(self):
        members = kb.parse_members(kb.ds_body(DEMO_HEADER, "D55DEMO1"))
        ds = kb.struct_type("D55DEMO1", members)
        self.assertEqual(ds.mnAmount.offset % C.alignment(MATH_NUMERIC), 0)
        self.assertEqual(ds.pReserved.offset % 8, 0)
        self.assertEqual(ds.__name__, "DSD55DEMO1")
        long_member = kb.parse_members("long nCount;")[0]
        self.assertEqual(C.sizeof(long_member["ctype"]), 4)

    def test_header_search_order(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            inc, inc64, sysinc = (os.path.join(tmp, d) for d in ("include", "include64", "sys"))
            for d in (inc, inc64, sysinc):
                os.mkdir(d)
            for d in (inc, sysinc):
                with open(os.path.join(d, "b55demo1.h" if d == inc else "jdekstrt.h"), "w") as f:
                    f.write("x")
            files = kb.header_files("B55DEMO1", [inc, inc64], sysinc)
            self.assertEqual(files[0], os.path.join(inc, "b55demo1.h"))
            self.assertEqual(files[1], os.path.join(inc64, "b55demo1.h"))
            self.assertEqual(files[2], os.path.join(sysinc, "jdekstrt.h"))
            self.assertEqual(len(files), len(set(files)))
            with open(os.path.join(inc64, "b55demo1.h"), "w") as f:
                f.write(DEMO_HEADER)
            found, body = kb.find_ds_body(files, "D55DEMO1")
            self.assertEqual(found, os.path.join(inc64, "b55demo1.h"))
            self.assertEqual(kb.find_ds_body(files, "D55NOPE"), (None, None))


class ValueTests(unittest.TestCase):
    def setUp(self):
        self.members = kb.parse_members(kb.ds_body(DEMO_HEADER, "D55DEMO1"))
        self.by = {m["name"]: m for m in self.members}
        self.ds = kb.struct_type("D55DEMO1", self.members)()

    def test_set_and_read(self):
        kb.set_member(self.ds, self.by["szSystemCode"], "00", set_numeric)
        kb.set_member(self.ds, self.by["cErrorCode"], "", set_numeric)
        kb.set_member(self.ds, self.by["mnAmount"], "-12.50", set_numeric)
        kb.set_member(self.ds, self.by["jdDate"], "2026-12-05", set_numeric)
        kb.set_member(self.ds, self.by["idCount"], "42", set_numeric)
        out = kb.read_members(self.ds, self.members)
        self.assertEqual(out["szSystemCode"], "00")
        self.assertEqual(out["cErrorCode"], "")
        self.assertEqual(out["mnAmount"], "-12.50")
        self.assertEqual(out["jdDate"], "12/05/2026")
        self.assertEqual(out["idCount"], "42")
        self.assertNotIn("pReserved", out)
        kb.set_member(self.ds, self.by["jdDate"], "", set_numeric)
        self.assertEqual(kb.read_members(self.ds, self.members)["jdDate"], "")
        kb.set_member(self.ds, self.by["jdDate"], "12/31/2026", set_numeric)
        self.assertEqual((self.ds.jdDate.nYear, self.ds.jdDate.nMonth), (2026, 12))

    def test_value_checks(self):
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["szSystemCode"], "12345", set_numeric)
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["cErrorCode"], "AB", set_numeric)
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["mnAmount"], "12a", set_numeric)
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["jdDate"], "31.12.2026", set_numeric)
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["idCount"], "x", set_numeric)
        with self.assertRaises(kb.BsfnError):
            kb.set_member(self.ds, self.by["pReserved"], "1", set_numeric)

    def test_resolve_inputs(self):
        members = [dict(m, alias=a) for m, a in zip(self.members, ["SY", "KY", "EV01", "AMT", "", "", "DL01", ""])]
        self.assertEqual(kb.resolve_inputs(members, {"sy": "00", "szUserDefinedCode": "MC"}),
                         {"szSystemCode": "00", "szUserDefinedCode": "MC"})
        with self.assertRaises(kb.BsfnError):
            kb.resolve_inputs(members, {"NOPE": "1"})
        twice = members + [dict(members[0], name="szSystemCode2")]
        with self.assertRaisesRegex(kb.BsfnError, "ambiguous"):
            kb.resolve_inputs(twice, {"SY": "00"})

    def test_parse_date_forms(self):
        for text in ("2026-12-05", "12/05/2026", "20261205"):
            d = kb.parse_date(text)
            self.assertEqual((d.nYear, d.nMonth, d.nDay), (2026, 12, 5))
        self.assertEqual(kb.parse_date(" ").nYear, 0)
        self.assertIsInstance(kb.parse_date(""), JDEDATE)


class InfoToolTests(DevCase):
    def test_info_from_local_header(self):
        self.header(self.client / "DV920" / "include", "b55demo1.h", DEMO_HEADER)
        res = self.run_tool("jde_bsfn_info", function="ValidateDemoCode")
        self.assertEqual(res["object"], "B55DEMO1")
        self.assertEqual(res["ds_template"], "D55DEMO1")
        self.assertTrue(res["callable"])
        self.assertTrue(res["header"].endswith("b55demo1.h"))
        p = {x["name"]: x for x in res["parameters"]}
        self.assertEqual(p["szSystemCode"], {"name": "szSystemCode", "alias": "SY", "type": "String", "length": 4,
                                             "decimals": 0, "required": True, "io": "I", "c_type": "JCHAR[5]"})
        self.assertEqual((p["mnAmount"]["length"], p["mnAmount"]["decimals"], p["mnAmount"]["io"]), (15, 2, "IO"))
        self.assertEqual(p["cErrorCode"]["length"], 1)
        self.assertEqual(p["idCount"]["length"], 0)
        self.assertEqual(p["pReserved"]["type"], "Pointer")

    def test_extra_include_dir_and_system_header(self):
        extra = self.tmp / "extra"
        extra.mkdir()
        self.header(extra, "b55demo1.h", DEMO_HEADER.replace("szDescription[31]", "szDescription[41]"))
        self.header(self.client / "DV920" / "include", "b55demo1.h", DEMO_HEADER)
        self.ctx = self.context(dev={"include_dirs": [str(extra)]})
        res = self.run_tool("jde_bsfn_info", function="ValidateDemoCode")
        self.assertTrue(res["header"].startswith(str(extra)))
        self.ctx = self.context()
        (self.client / "DV920" / "include" / "b55demo1.h").unlink()
        self.header(self.client / "system" / "include", "jdekstrt.h", DEMO_HEADER)
        res = self.run_tool("jde_bsfn_info", function="ValidateDemoCode")
        self.assertTrue(res["header"].endswith("jdekstrt.h"))

    def test_info_from_checked_in_par(self):
        header = "typedef struct tagDSD55DEMO4 {\n JCHAR szCompany[6];\n} DSD55DEMO4;\n"
        par = make_par({"include/b55demo3.h": b"old", "include64/b55demo3.h": header.encode("latin-1"),
                        "specs.zip": make_par({"BUSFUNC/DemoCentralHeader.xml": b"<x/>"})})
        self.backend.ports["tables"].db["Central Objects - DV920"]["F98780R"] = [
            {"OMWOBJID": "B55DEMO3", "RLS": "E920", "JDEVERS": "", "USER": "DEMO", "UTIME": "2026-12-01T10:00:00Z",
             "OMRBLOB": par}]
        res = self.run_tool("jde_bsfn_info", function="DemoCentralHeader")
        self.assertTrue(res["callable"])
        self.assertIn("F98780R B55DEMO3 include64/b55demo3.h", res["header"])
        self.assertEqual(res["parameters"][0]["length"], 5)

    def test_info_without_header(self):
        res = self.run_tool("jde_bsfn_info", function="DemoNoHeader")
        self.assertFalse(res["callable"])
        self.assertIn("note", res)
        self.assertEqual([(x["name"], x["type"], x["length"]) for x in res["parameters"]],
                         [("szCompany", "String", 5), ("mnQuantity", "Math Numeric", 15)])
        self.assertIsNone(res["header"])

    def test_central_fallback_respects_policy(self):
        self.allowed = ["Batch - *"]
        self.ctx = self.context()
        res = self.run_tool("jde_bsfn_info", function="DemoCentralHeader")
        self.assertFalse(res["callable"])
        self.assertFalse(any(c[0] == "F98780R" for c in self.backend.ports["tables"].calls))

    def test_info_errors(self):
        with self.assertRaisesRegex(OpError, "case-sensitive"):
            self.run_tool("jde_bsfn_info", function="validatedemocode")
        with self.assertRaisesRegex(OpError, "bad function"):
            self.run_tool("jde_bsfn_info", function="X;Y")
        res = self.run_tool("jde_bsfn_info", function="DemoNoStructure")
        self.assertEqual(res["parameters"], [])
        self.assertTrue(res["callable"])


class CallToolTests(DevCase):
    def setUp(self):
        super().setUp()
        self.header(self.client / "DV920" / "include", "b55demo1.h", DEMO_HEADER)

    def test_call_success(self):
        res = self.run_tool("jde_bsfn_call", function="ValidateDemoCode",
                            inputs={"SY": "00", "szUserDefinedCode": "MC", "mnAmount": 2.25, "DATE01": "2026-12-05"})
        self.assertEqual(res["return_code"], 0)
        self.assertEqual(res["result"], "success")
        self.assertEqual(res["environment"], "DV920")
        self.assertEqual(res["outputs"]["szDescription"], "Demo code MC")
        self.assertEqual(res["outputs"]["mnAmount"], "4.50")
        self.assertEqual(res["outputs"]["idCount"], "7")
        self.assertEqual(res["outputs"]["jdDate"], "12/05/2026")
        self.assertEqual(res["errors"], [])

    def test_call_error_has_message_title(self):
        res = self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={"SY": "00", "KY": "XX"})
        self.assertEqual(res["result"], "error")
        self.assertEqual(res["errors"], [{"code": "0002", "member_id": 2, "level": "error", "subtext": "F0005",
                                          "text": "Record Invalid"}])
        self.assertEqual(res["outputs"]["cErrorCode"], "1")

    def test_call_input_errors(self):
        with self.assertRaisesRegex(OpError, "unknown member"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={"NOPE": "1"})
        with self.assertRaisesRegex(OpError, "longer than"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={"SY": "TOOLONG"})
        with self.assertRaisesRegex(OpError, "text or number"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={"SY": ["00"]})
        with self.assertRaisesRegex(OpError, "cannot be called"):
            self.run_tool("jde_bsfn_call", function="DemoNoHeader", inputs={})
        with self.assertRaisesRegex(OpError, "no data structure"):
            self.run_tool("jde_bsfn_call", function="DemoNoStructure", inputs={})
        self.assertEqual(self.backend.ports["bsfn"].calls, [])

    def test_call_needs_write_environment(self):
        self.write_environments = ["PY920"]
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "not allowed in environment DV920"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={"SY": "00"})
        self.assertEqual(self.backend.ports["bsfn"].calls, [])

    def test_call_needs_build_mode_and_action(self):
        self.mode = "read"
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "read-only"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={})
        self.mode = "build"
        self.ctx = self.context()
        import dataclasses
        self.ctx.policy = dataclasses.replace(self.ctx.policy,
                                              refused_actions=self.ctx.policy.refused_actions | {"bsfn_call"})
        with self.assertRaisesRegex(OpError, "refuses 'bsfn_call'"):
            self.run_tool("jde_bsfn_call", function="ValidateDemoCode", inputs={})


if __name__ == "__main__":
    unittest.main()
