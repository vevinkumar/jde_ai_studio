"""PAR checks, spec counts, staging plans, file placement and the row layouts of table headers."""
import ctypes as C
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.test_omw_fakes import TABLES, b64, gbrspec, make_par, sha, specs_of, ube_specs, zip_bytes

from jde_runner.kernel import omw_par as P
from jde_runner.kernel.base import KernelError
from jde_runner.kernel.omw import ALLOWED_CALLS, check_pti_call
from jde_runner.kernel.omw_jdb import Layout, parse_header, to_date, to_number


class TransportTests(unittest.TestCase):
    def test_decode_checks_hash(self):
        data = b"PK demo"
        self.assertEqual(P.decode_b64(b64(data), sha(data), "x"), data)
        self.assertEqual(P.decode_b64(b64(data), sha(data).upper(), "x"), data)
        with self.assertRaisesRegex(P.ParError, "SHA-256 mismatch"):
            P.decode_b64(b64(data), sha(b"other"), "x")
        with self.assertRaisesRegex(P.ParError, "SHA-256 mismatch"):
            P.decode_b64(b64(data), "", "x")
        with self.assertRaisesRegex(P.ParError, "base64"):
            P.decode_b64("not base64!!", None, "x")
        with self.assertRaisesRegex(P.ParError, "empty"):
            P.decode_b64("", None, "x")


class ParTests(unittest.TestCase):
    def test_check_par(self):
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1"))
        P.check_par(par, "r55demo1")
        with self.assertRaisesRegex(P.ParError, "not one row of R55DEMO2"):
            P.check_par(par, "R55DEMO2")
        with self.assertRaisesRegex(P.ParError, "missing specs.zip"):
            P.check_par(zip_bytes({"F9860.xml": b"<F9860/>"}), "R55DEMO1")
        with self.assertRaisesRegex(P.ParError, "not a zip"):
            P.check_par(b"plain text", "R55DEMO1")

    def test_utf16_rows_and_foreign_function_rows(self):
        xml = '<F9860><row><col name="SIOBNM">B55DEMO1</col><col name="SIFUNO">BSFN</col></row></F9860>'
        par = zip_bytes({"specs.zip": zip_bytes({}), "F9860.xml": xml.encode("utf-16")})
        self.assertEqual(P.ol_rows(par)["F9860"][0]["SIFUNO"], "BSFN")
        bad = make_par("B55DEMO1", "BSFN", {}, f9862=[{"SIOBNM": "B55OTHER", "SIFCTNM": "F"}])
        with self.assertRaisesRegex(P.ParError, "F9862 row of B55OTHER"):
            P.checked_ol_rows(bad, "B55DEMO1")

    def test_counts_and_diffs(self):
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", events=3, lines=4))
        want = P.spec_counts(par)
        self.assertEqual(sum(want["GBRSPEC"].values()), 12)
        self.assertEqual(len(want["RDASPEC"]), 2)
        self.assertEqual(P.spec_counts(specs_of(par)), want)
        self.assertEqual(P.count_diffs(want, want), [])
        short = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", events=1, lines=4))
        diffs = P.count_diffs(want, P.spec_counts(short))
        self.assertTrue(any(d.startswith("GBRSPEC: PAR 3 files / 12 records, loaded 1 / 4") and "missing" in d
                            for d in diffs), diffs)
        summary = P.count_summary(want, P.spec_counts(short))
        self.assertEqual(summary["GBRSPEC"], {"par": [3, 12], "loaded": [1, 4]})
        fewer_lines = dict(ube_specs("R55DEMO1", events=3, lines=4))
        fewer_lines["GBRSPEC/EVNEW-0000.xml"] = gbrspec(2)
        d = P.count_diffs(want, P.spec_counts(make_par("R55DEMO1", "UBE", fewer_lines)))
        self.assertIn("record count differs: EVNEW-0000", d[0])

    def test_stage_plan(self):
        plan = P.stage_plan(specs_of(make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1"))))
        self.assertEqual(plan["deletes"]["RDASPEC"], {("R55DEMO1", "+")})
        self.assertIn((2, "R55DEMO1", "+"), plan["deletes"]["GBRLINK"])
        self.assertEqual(plan["deletes"]["GBRSPEC"], {("EVNEW-0000",), ("EVNEW-0001",)})
        self.assertEqual(P.stage_order(plan["deletes"], plan["by_type"])[0], "GBRSPEC")
        no_er = P.stage_plan(zip_bytes({"RDASPEC/R55DEMO1.+.1.0.0.0.0.xml": b"<x/>"}))
        self.assertEqual(no_er["links"], {(2, "R55DEMO1", "+")})
        tble = P.stage_plan(zip_bytes({"DDTABL/F55DEMO1.xml": b"<x/>", "DDCLMN/F55DEMO1.MCU.xml": b"<x/>"}))
        self.assertEqual(tble["deletes"], {"DDTABL": {("F55DEMO1",)}, "DDCLMN": {("F55DEMO1",)}})
        with self.assertRaisesRegex(P.ParError, "not supported"):
            P.stage_plan(zip_bytes({"WEIRD/F55DEMO1.xml": b"<x/>"}))
        with self.assertRaisesRegex(P.ParError, "no delete rule"):
            P.stage_plan(zip_bytes({"BUSFUNC/DemoFunction.xml": b"<x/>"}))

    def test_version_spec_keys(self):
        z = zip_bytes({"RDASPEC/R55DEMO1.DEMO0001.1.0.0.0.0.xml": b"<x/>",
                       "RDASPEC/R55DEMO1.DEMO0001.7.3.0.0.0.xml": b"<x/>",
                       "RDASPEC/R55DEMO1.DEMO0001.6.3.1.0.0.xml": b"<x/>",
                       "RDASPEC/R55DEMO1.DEMO0001.6.3.2.0.0.xml": b"<x/>"})
        self.assertEqual(P.version_spec_keys(z, "R55DEMO1", "DEMO0001"), [(1,), (6, 3), (7, 3)])
        for name in ("RDASPEC/R55DEMO1.OTHER.1.0.0.0.0.xml", "RDATEXT/R55DEMO1.DEMO0001.1.0.0.0.0.xml",
                     "RDASPEC/R55DEMO1.DEMO0001.3.1.0.0.0.xml", "RDASPEC/R55DEMO1.DEMO0001.1.xml"):
            with self.assertRaises(P.ParError, msg=name):
                P.version_spec_keys(zip_bytes({name: b"<x/>"}), "R55DEMO1", "DEMO0001")
        with self.assertRaises(P.ParError):
            P.version_spec_keys(zip_bytes({"RDASPEC/R55DEMO1.+.1.0.0.0.0.xml": b"x"}), "R55DEMO1", "+")

    def test_build_need(self):
        bsfn = make_par("B55DEMO1", "BSFN", {}, srclng="C")
        self.assertEqual(P.build_need("BSFN", bsfn)["kind"], "C business function")
        self.assertEqual(P.build_need("BSFN", make_par("N55DEMO1", "BSFN", {}, srclng="NER"))["kind"], "NER")
        ter = make_par("F55DEMO1", "TBLE", {"DDTABL/F55DEMO1.xml": b"<x/>", "GBRSPEC/EV1.xml": gbrspec(1)})
        self.assertEqual(P.build_need("TBLE", ter)["kind"], "table event rules")
        self.assertIsNone(P.build_need("TBLE", make_par("F55DEMO1", "TBLE", {"DDTABL/F55DEMO1.xml": b"<x/>"})))
        self.assertIsNone(P.build_need("UBE", make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1"))))

    def test_default_system_code(self):
        self.assertEqual(P.default_system_code("F56DEMO1"), "56")
        self.assertEqual(P.default_system_code("GT5800001"), "58")
        self.assertEqual(P.default_system_code("bv5500001"), "55")
        with self.assertRaises(P.ParError):
            P.default_system_code("DEMO")


class FileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))
        self.saved = []

    def keep(self, tag, data):
        self.saved.append((tag, data))

    def test_extra_files(self):
        out = P.extra_files("B55DEMO1", {"B55DEMO1.c": b64(b"c"), "include/B55DEMO1.h": b64(b"h"),
                                         "source64/b55demo1.c": {"b64": b64(b"c64"), "sha256": sha(b"c64")}})
        self.assertEqual(sorted(out), ["include/B55DEMO1.h", "source/B55DEMO1.c", "source64/b55demo1.c"])
        for bad in ({"../x/B55DEMO1.c": b64(b"c")}, {"source/B55OTHER.c": b64(b"c")},
                    {"source/B55DEMO1.exe": b64(b"c")}, {"bin64/B55DEMO1.c": b64(b"c")},
                    {"B55DEMO1.c": {"b64": b64(b"c"), "sha256": sha(b"x")}}):
            with self.assertRaises(P.ParError, msg=str(bad)):
                P.extra_files("B55DEMO1", bad)

    def test_place_files_backups_and_64_bit_rule(self):
        (self.dir / "source").mkdir()
        (self.dir / "source" / "B55DEMO1.c").write_bytes(b"old c")
        (self.dir / "source64").mkdir()
        (self.dir / "source64" / "b55demo1.c").write_bytes(b"generated 64")
        (self.dir / "include").mkdir()
        (self.dir / "include" / "B55DEMO1.h").write_bytes(b"h")
        (self.dir / "include64").mkdir()
        (self.dir / "include64" / "b55demo1.h").write_bytes(b"generated h64")
        files = {"source/B55DEMO1.c": b"new c", "source64/B55DEMO1.c": b"new c64",
                 "include/B55DEMO1.h": b"h", "include64/B55DEMO1.h": b"h64"}
        out = P.place_files(self.dir, files, self.keep)
        self.assertEqual((self.dir / "source" / "B55DEMO1.c").read_bytes(), b"new c")
        self.assertEqual((self.dir / "source64" / "b55demo1.c").read_bytes(), b"new c64")   # 32-bit changed
        self.assertEqual((self.dir / "include64" / "b55demo1.h").read_bytes(), b"generated h64")  # kept
        self.assertTrue((self.dir / "include" / "B55DEMO1.h").exists())
        self.assertEqual([t for t, _ in self.saved], ["source_B55DEMO1.c", "source64_B55DEMO1.c"])
        self.assertEqual(sum(1 for o in out if o.get("unchanged")), 2)
        again = P.place_files(self.dir, files, self.keep)
        self.assertTrue(all(o.get("unchanged") for o in again))

    def test_new_32_bit_file_rewrites_its_64_bit_file(self):
        (self.dir / "include64").mkdir()
        (self.dir / "include64" / "b55demo1.h").write_bytes(b"generated h64")
        P.place_files(self.dir, {"include/B55DEMO1.h": b"h", "include64/B55DEMO1.h": b"h64"}, self.keep)
        self.assertEqual((self.dir / "include" / "b55demo1.h").read_bytes(), b"h")          # new: lower case
        self.assertEqual((self.dir / "include64" / "b55demo1.h").read_bytes(), b"h64")
        self.assertEqual([t for t, _ in self.saved], ["include64_B55DEMO1.h"])

    def test_place_headers(self):
        par = make_par("F55DEMO1", "TBLE", {"DDTABL/F55DEMO1.xml": b"<x/>"},
                       files={"include/F55DEMO1.h": b"h", "include64/F55DEMO1.h": b"h64", "source/X.c": b"c"})
        (self.dir / "include").mkdir()
        (self.dir / "include" / "f55demo1.h").write_bytes(b"older")
        out = P.place_headers(self.dir, par, self.keep)
        self.assertEqual(len(out), 2)
        self.assertEqual((self.dir / "include" / "f55demo1.h").read_bytes(), b"h")
        self.assertEqual((self.dir / "include64" / "f55demo1.h").read_bytes(), b"h64")
        self.assertEqual(self.saved, [("include_F55DEMO1.h", b"older")])
        self.assertFalse((self.dir / "source").exists())


class PtiPolicyTests(unittest.TestCase):
    def test_allowed_calls_pass(self):
        for name in ALLOWED_CALLS:
            check_pti_call(name)

    def test_refused_calls(self):
        for name in ("ptiOMWCheckInObjectFromProject", "ptiOMWLoadProjectFromPAR", "ptiCALoadProjectFromPAR",
                     "ptiOMWPromoteObjectsinProject", "ptiOMWChangeProjectStatus", "ptiOMWDeleteOMWObject",
                     "ptiOMWRollbackProjectFromF96700R", "ptiOMWRestoreProjectFromF96700R",
                     "ptiOMWTransferObject", "ptiOMWCheckOutObjectToProject", "ptiOMWExportObjectFromProject"):
            with self.assertRaises(KernelError, msg=name):
                check_pti_call(name)


class FinishTests(unittest.TestCase):
    def test_session_left_open_after_import_or_restore(self):
        from types import SimpleNamespace
        from jde_runner.kernel.omw import OmwSession
        for leave, expect_open in ((True, False), (False, True)):
            s = OmwSession.__new__(OmwSession)
            s.b = SimpleNamespace(huser=C.c_void_p(5), henv=C.c_void_p(6))
            s.leave_open = leave
            s.finish()
            self.assertEqual(bool(s.b.huser) and bool(s.b.henv), expect_open)


class HeaderTests(unittest.TestCase):
    def test_layout_from_header(self):
        lay = Layout("F55DEMO1", TABLES["header_f55demo1"])
        self.assertEqual([m for m, _, _ in lay.fields], ["mcu", "dl01", "amt", "dte", "ev01", "ukid"])
        self.assertEqual(lay.fields[0], ("mcu", "string", 13))
        self.assertEqual(lay.fields[4], ("ev01", "char", 0))
        self.assertEqual([m for m, _, _ in lay.key_fields(2)], ["dl01", "ukid"])
        self.assertEqual(lay.row_class.mcu.size, 13 * C.sizeof(C.c_wchar))
        with self.assertRaises(KernelError):
            lay.key_fields(3)
        with self.assertRaises(KernelError):
            Layout("F55DEMO9", TABLES["header_f55demo1"])

    def test_unsupported_member(self):
        with self.assertRaisesRegex(KernelError, "not supported"):
            parse_header("typedef struct { JDEUTIME abutime; } F55X;")

    def test_value_conversion(self):
        self.assertEqual(to_number(" 12.50 ", "x"), "12.50")
        self.assertEqual(to_number("", "x"), "0")
        with self.assertRaisesRegex(ValueError, "not a number"):
            to_number("56RINO=1", "F55DEMO2.DOCO")
        self.assertEqual(to_date("01/02/2026").isoformat(), "2026-01-02")
        self.assertIsNone(to_date(""))
        with self.assertRaises(ValueError):
            to_date("2026-13-40")


if __name__ == "__main__":
    unittest.main()
