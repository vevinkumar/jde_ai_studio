"""Version specs zips built by jdekit's version builder, installed with jde_omw_version_specs: data selection
and sequencing records plus processing option values (PODATA member)."""
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

from tests.test_omw_fakes import FIXTURES, b64, make_ctx, run, sha, zip_bytes

JDEKIT_SRC = Path(__file__).resolve().parents[2] / "jdekit" / "src"
if str(JDEKIT_SRC) not in sys.path:
    sys.path.insert(0, str(JDEKIT_SRC))

from jdekit import api  # noqa: E402
from jdekit.specs import FixtureSpecs  # noqa: E402

from jde_runner.context import OpError  # noqa: E402
from jde_runner.kernel import omw_par as P  # noqa: E402

UBE = {"report": "R55DEMO1", "version": "DEMO0001", "from": "XJDE0001", "description": "Company 00001 only",
       "sections": [{"id": 1, "view": "V55DEMO1", "data_selection": 'BC F55DEMO1.CO = "00001"',
                     "sort": [["F55DEMO1", "MCU", "break"]]}],
       "po_template": "T55DEMO1", "po": {"szDefaultCompany_CO": "00001", "4": "12/31/2026", "mnLimit_MATH01": "12.5"}}
APPL = {"application": "P55DEMO1", "version": "DEMO0001", "from": "ZJDE0001", "po_template": "T55DEMO1",
        "description": "Default company 00002", "po": {"szDefaultCompany_CO": "00002"}}


def build(kind: str, defn: dict) -> bytes:
    specs = FixtureSpecs(json.loads((FIXTURES / "build_version_specs.json").read_text(encoding="utf-8")))
    return api.build(kind, json.loads(json.dumps(defn)), specs).par


def install(ctx, obj: str, data: bytes, project: str, version: str = "DEMO0001"):
    return run(ctx, "jde_omw_version_specs", project=project, object=obj, version=version, specs_b64=b64(data),
               sha256=sha(data))


def po_member(data: bytes) -> dict:
    z = zipfile.ZipFile(io.BytesIO(data))
    return json.loads(next(z.read(n) for n in z.namelist() if n.startswith("PODATA/")))


class BuiltZipTests(unittest.TestCase):
    def test_batch_version_records_and_values(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        data = build("ube_version", UBE)
        res = install(ctx, "R55DEMO1", data, "PRJ100_01")
        self.assertEqual(res["type"], "UBEVER")
        self.assertEqual(res["replaced_keys"], [[6, 1], [7, 1]])
        self.assertEqual(res["records"], len(zipfile.ZipFile(io.BytesIO(data)).namelist()))
        po = res["processing_options"]
        self.assertEqual((po["template"], po["template_set"]), ("T55DEMO1", False))
        self.assertEqual(po["kept"], ["cSuppressAutoFind_EV01"])
        self.assertEqual(s.po[("R55DEMO1", "DEMO0001")],
                         ("T55DEMO1", "00001|Y|12.5|20261231\x001|T55DEMO1|1|2|3|4\x00\x00"))
        self.assertEqual(len(res["backups"]), 2)
        old = json.loads(Path(res["backups"][1]).read_text())
        self.assertEqual(old["template"], "T55DEMO1")
        names = [c[0] for c in s.calls]
        self.assertLess(names.index("put_version_specs"), names.index("put_version_po"))

    def test_interactive_version_values_only(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        data = build("appl_version", APPL)
        res = install(ctx, "P55DEMO1", data, "PRJ100_01N")
        self.assertEqual((res["type"], res["replaced_keys"], res["records"]), ("APPLVER", [], 0))
        self.assertTrue(res["processing_options"]["template_set"])
        self.assertEqual(s.po[("P55DEMO1", "DEMO0001")], ("T55DEMO1", po_member(data)["podata"]))
        self.assertNotIn("put_version_specs", [c[0] for c in s.calls])

    def test_batch_version_values_only(self):
        ctx = make_ctx(self)
        data = build("ube_version", dict(UBE, sections=[]))
        res = install(ctx, "R55DEMO1", data, "PRJ100_01")
        self.assertEqual((res["type"], res["records"]), ("UBEVER", 0))

    def test_refusals(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        with self.assertRaisesRegex(OpError, "not a version \\(UBEVER or APPLVER\\) of project PRJ100_01"):
            install(ctx, "P55DEMO1", build("appl_version", APPL), "PRJ100_01")
        rda = zip_bytes({"RDASPEC/P55DEMO1.DEMO0001.7.1.0.0.0.xml": b"<x/>"})
        with self.assertRaisesRegex(OpError, "batch versions only"):
            install(ctx, "P55DEMO1", rda, "PRJ100_01N")
        s.po[("P55DEMO1", "DEMO0001")] = ("T55OTHER", "x\x001|T55OTHER|1\x00\x00")
        with self.assertRaisesRegex(OpError, "template is T55OTHER, the specs are for T55DEMO1"):
            install(ctx, "P55DEMO1", build("appl_version", APPL), "PRJ100_01N")
        with self.assertRaisesRegex(OpError, "member is for P55DEMO1\\|DEMO0001, not P55DEMO1\\|DEMO0002"):
            data = build("appl_version", APPL)
            z = zipfile.ZipFile(io.BytesIO(data))
            moved = zip_bytes({"PODATA/P55DEMO1.DEMO0002.json": z.read("PODATA/P55DEMO1.DEMO0001.json")})
            ctx2 = make_ctx(self, scope_names=["P55DEMO*"])
            install(ctx2, "P55DEMO1", moved, "PRJ100_01N", version="DEMO0002")
        self.assertNotIn("put_version_po", [c[0] for c in s.calls])


class PodataTests(unittest.TestCase):
    DOC = {"object": "P55DEMO1", "version": "DEMO0001", "template": "T55DEMO1", "format": "1",
           "items": [{"item": 1, "name": "a", "value": "X", "set": True},
                     {"item": 2, "name": "b", "value": " ", "set": False}],
           "podata": "X| \x001|T55DEMO1|1|2\x00\x00"}

    def test_check_doc(self):
        po = P.check_po_doc(self.DOC, "P55DEMO1", "DEMO0001")
        self.assertEqual(po["items"], [(1, "a", "X", True), (2, "b", " ", False)])
        for change, msg in [({"podata": "other"}, "does not match"), ({"template": ""}, "template"),
                            ({"format": "2"}, "format"), ({"items": []}, "no items"),
                            ({"items": [{"item": 1, "value": "a|b", "set": True}]}, "not allowed"),
                            ({"items": [{"item": 1, "value": "a", "set": True}] * 2}, "twice"),
                            ({"items": [{"item": "1", "value": "a", "set": True}]}, "needs item")]:
            with self.assertRaisesRegex(P.ParError, msg):
                P.check_po_doc(dict(self.DOC, **change), "P55DEMO1", "DEMO0001")

    def test_merge(self):
        po = P.check_po_doc(self.DOC, "P55DEMO1", "DEMO0001")
        text, info = P.merge_podata(po, "T55DEMO1", "Q|Z\x001|T55DEMO1|1|2\x00\x00")
        self.assertEqual(text, "X|Z\x001|T55DEMO1|1|2\x00\x00")
        self.assertEqual((info["set"], info["kept"], info["template_set"]), (["a"], ["b"], False))
        text, info = P.merge_podata(po, "", "")
        self.assertEqual(text, self.DOC["podata"])
        self.assertTrue(info["template_set"])
        self.assertEqual(P.decode_podata("1|2", [5, 6]), {5: "1", 6: "2"})

    def test_zip_members(self):
        doc = json.dumps(self.DOC).encode()
        z = zip_bytes({"PODATA/P55DEMO1.DEMO0001.json": doc})
        self.assertEqual(P.version_zip(z, "P55DEMO1", "DEMO0001")["keys"], [])
        for files in ({"PODATA/P55DEMO1.OTHER.json": doc}, {"PODATA/P55DEMO1.DEMO0001.json": b"{bad"},
                      {"OTHER/x.xml": b"<x/>"}, {}):
            with self.assertRaises(P.ParError, msg=str(list(files))):
                P.version_zip(zip_bytes(files), "P55DEMO1", "DEMO0001")


if __name__ == "__main__":
    unittest.main()
