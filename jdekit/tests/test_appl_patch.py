import io
import unittest
import xml.etree.ElementTree as ET
import zipfile

from tests.test_appl_build import b64, build, demo, record, spec_texts
from jdekit import api, read
from jdekit.errors import BuildError
from jdekit.par import read as read_par


def patch_defn(par: bytes) -> dict:
    return {
        "source_par_b64": b64(par),
        "texts": {"2024": "Work With Demo Rows (changed)"},
        "forms": {
            "W55DEMO1A": {
                "variables": [{"name": "frm_mnCount", "dd": "MATH01"}],
                "filters": [{"name": "DocType", "table": "F55DEMO1", "dd": "DCTO", "label": "Doc Type", "top": 9,
                             "label_left": 340, "edit_left": 445}],
                "er": [{"object": "Grid", "event": "row_is_selected",
                        "append": ["VA frm_mnCount = GC Amount", "FC DocType = GC OrderType"]},
                       {"object": "HC Find", "event": "button_clicked", "er": ["VA frm_mnCount = 0"]},
                       {"object": None, "event": "post_dialog_is_initialized", "match": "Press Button(HC F&ind)",
                        "er": ["// auto find", "<<statement>>"]}]},
            "W55DEMO1B": {
                "fields": [{"name": "Notes", "dd": "DL02", "label": "Notes", "top": 300, "label_left": 13,
                            "edit_left": 115}],
                "interconnect": [{"dd": "DL01", "bc": "F55DEMO1.DL01"}],
                "er": [{"object": None, "event": "dialog_is_initialized", "prepend": ["FC Notes = FI szDescription"]},
                       {"object": "FC Active", "event": "button_clicked", "append": ["FC Notes = <Blank>"]}]},
            "W55DEMO1E": {
                "columns": [{"table": "F55DEMO1", "dd": "MATH01", "title": "Total", "hidden": True}],
                "er": [{"object": "HC Select", "event": "button_clicked",
                        "append": ["Call Form(P55DEMO1, W55DEMO1B) GC BusinessUnit -> szMCU, "
                                   "GC Description -> szDescription"]}]},
            "S55DEMO1A": {"er": [{"object": "PB Find", "event": "button_clicked", "er": ["Notify Parent"]}]}}}


class ApplPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = build("appl", demo()).par
        cls.res = build("appl_patch", patch_defn(cls.base))
        cls.before = spec_texts(cls.base)
        cls.after = spec_texts(cls.res.par)

    def test_result(self):
        r = self.res
        self.assertEqual((r.kind, r.object, r.omw_type), ("appl_patch", "P55DEMO1", "APPL"))
        self.assertRegex(r.summary[0], r"P55DEMO1: \d+ spec files changed, \d+ added")
        self.assertEqual(r.warnings, [])

    def test_untouched_files_kept(self):
        pb, pa = read_par(self.base), read_par(self.res.par)
        self.assertEqual(list(pa.members), list(pb.members))
        for m in ("F9860.xml", "F9861.xml", "F9865.xml", "manifest.xml"):
            self.assertEqual(pa.members[m], pb.members[m])
        same = [n for n in pb.specs if pa.specs.get(n) == pb.specs[n]]
        self.assertGreater(len(same), 300)
        for n in same:
            self.assertEqual(pa.spec_info[n], pb.spec_info[n])
        self.assertEqual(list(pa.specs)[:len(pb.specs)], list(pb.specs))      # old order kept, new ones after
        old_keys = {n for n in pb.specs if n.startswith("GBRSPEC/")}
        self.assertTrue(old_keys <= set(pa.specs))

    def test_counters(self):
        app_b = record(self.before["FDASPEC/P55DEMO1.1..0.0.0.xml"])
        app_a = record(self.after["FDASPEC/P55DEMO1.1..0.0.0.xml"])
        self.assertEqual(int(app_a.get("NextTextId")), int(app_b.get("NextTextId")) + 5)
        fa = record(self.after["FDASPEC/P55DEMO1.2.W55DEMO1A.0.0.0.xml"])
        fb = record(self.before["FDASPEC/P55DEMO1.2.W55DEMO1A.0.0.0.xml"])
        self.assertEqual(int(fa.get("NextObjectId")), int(fb.get("NextObjectId")) + 2)
        tids = [int(n.split(".")[1]) for n in self.after if n.startswith("FDATEXT/")]
        self.assertLess(max(tids), int(app_a.get("NextTextId")))

    def test_new_controls(self):
        new = [n for n in self.after if n not in self.before]
        edit = next(record(self.after[n]) for n in new if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1A.")
                    and "FDAEditControl" in self.after[n])
        self.assertEqual(edit.get("CompareStyle"), "EQ")
        self.assertEqual(edit.get("LeftCoordinate"), "445")
        field = next(record(self.after[n]) for n in new if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1B.")
                     and "FDAEditControl" in self.after[n])
        self.assertEqual(int(field.get("StandardFlags")), 0x80003800)          # non-database field
        col = next(record(self.after[n]) for n in new if n.startswith("FDASPEC/P55DEMO1.5.W55DEMO1E."))
        self.assertEqual(col.get("Flags"), "143360")
        self.assertEqual(col.get("SequenceNumber"), "3")
        self.assertEqual(ET.fromstring(self.after["FDATEXT/P55DEMO1.2024.  .xml"]).text,
                         "Work With Demo Rows (changed)")

    def test_interconnect(self):
        ds = ET.fromstring(self.after["DSTMPL/W55DEMO1B.xml"])
        det = ds[0]
        self.assertEqual([d.get("FieldName") for d in det], ["szMCU", "szDescription"])
        self.assertEqual(ds.get("NextItemID"), "3")
        self.assertEqual(ds.get("LengthInVersData"), str(26 + 62))
        ext = self.after["FDASPEC/P55DEMO1.8.W55DEMO1B.0.272.0.xml"]
        self.assertIn('dataItem="szDescription"', ext)
        rules = "".join(x for n, x in self.after.items() if n.startswith("GBRSPEC/"))
        self.assertIn('<ERPARAM idItem="2" idType="String" wCopyWord="IN">', rules)  # Call Form to the new member

    def test_event_rules(self):
        d = api.diff(self.base, self.res.par)
        self.assertIn("+    // auto find", d.replace("      +", "+"))
        desc = read.describe(self.res.par)["event_rules"]
        self.assertIn("Notify Parent", desc)
        variables = next(x for n, x in self.after.items() if n.startswith("GBRSPEC/") and "frm_mnCount" in x
                         and "GBRVAR" in x)
        self.assertIn('idVariable="102"', variables)
        new_links = [n for n in self.after if n.startswith("GBRLINK/") and n not in self.before]
        # HC Find (5) and the subform push button get new events; the other edits append to existing ones
        self.assertEqual(sorted(new_links), ["GBRLINK/1.P55DEMO1..S55DEMO1A.23.0.xml",
                                             "GBRLINK/1.P55DEMO1..W55DEMO1A.5.0.xml"])
        zi = zipfile.ZipFile(io.BytesIO(read_par(self.res.par).members["specs.zip"]))
        for info in zi.infolist():
            if info.filename.startswith("GBRSPEC/"):
                self.assertEqual(info.comment, str(len(ET.fromstring(zi.read(info)))).encode())

    def test_patch_of_clone_and_variables_spec_created(self):
        clone = build("appl_clone", {"source_par_b64": b64(self.base), "name": "P55DEMO2"})
        res = build("appl_patch", {"source_par_b64": b64(clone.par), "forms": {"W55DEMO2C": {
            "variables": [{"name": "frm_szNote", "dd": "DL01"}],
            "er": [{"object": "GC Company", "event": "col_is_exited", "er": ["VA frm_szNote = GC Company"]}]}}})
        after = spec_texts(res.par)
        self.assertIn("GBRLINK/1.P55DEMO2..W55DEMO2C.0.65535.xml", after)
        self.assertIn('idVariable="100"', "".join(after.values()))


class ApplPatchErrors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = build("appl", demo()).par

    def fails(self, msg: str, forms: dict, **extra):
        with self.assertRaisesRegex(BuildError, msg):
            build("appl_patch", {"source_par_b64": b64(self.base), "forms": forms, **extra})

    def test_errors(self):
        self.fails("overlaps an existing control", {"W55DEMO1A": {"filters": [
            {"name": "X", "table": "F55DEMO1", "dd": "DCTO", "top": 9, "label_left": 13, "edit_left": 83}]}})
        self.fails("already has a field", {"W55DEMO1B": {"fields": [
            {"name": "X", "table": "F55DEMO1", "dd": "MCU", "top": 400, "label_left": 13, "edit_left": 115}]}})
        self.fails("a filter needs a table column", {"W55DEMO1A": {"filters": [
            {"name": "X", "dd": "DCTO", "top": 9, "label_left": 340, "edit_left": 445}]}})
        self.fails("top and edit_left are required", {"W55DEMO1A": {"filters": [
            {"name": "X", "table": "F55DEMO1", "dd": "DCTO"}]}})
        self.fails("already in the grid", {"W55DEMO1A": {"columns": [{"table": "F55DEMO1", "dd": "MCU"}]}})
        self.fails("unknown object HC Nope", {"W55DEMO1A": {"er": [
            {"object": "HC Nope", "event": "button_clicked", "append": []}]}})
        self.fails("no event rules to match", {"W55DEMO1A": {"er": [
            {"object": "HC Close", "event": "button_clicked", "match": "x", "er": []}]}})
        self.fails("matches 0 statements", {"W55DEMO1A": {"er": [
            {"object": None, "event": "post_dialog_is_initialized", "match": "Nope", "er": []}]}})
        self.fails("already has event rules", {"W55DEMO1A": {"er": [
            {"object": None, "event": "post_dialog_is_initialized", "er": ["// x"]}]}})
        self.fails("already exists", {"W55DEMO1A": {"variables": [{"name": "frm_MCU", "dd": "MCU"}]}})
        self.fails("member already exists", {"W55DEMO1B": {"interconnect": [{"dd": "MCU", "field": "szMCU"}]}})
        self.fails("has no form W55DEMO1Z", {"W55DEMO1Z": {"er": []}})
        self.fails("changes nothing", {})
        self.fails("no text record", {}, texts={"9999": "x"})
        self.fails("unknown: colums", {"W55DEMO1A": {"colums": []}})
        ube = build("ube_version", {"report": "R55DEMO1", "version": "VER0001",
                                    "sections": [{"id": 1, "view": "V55DEMO1", "data_selection": ""}]})
        with self.assertRaisesRegex(BuildError, "not a PAR|not an interactive application"):
            build("appl_patch", {"source_par_b64": b64(ube.par), "forms": {}})


if __name__ == "__main__":
    unittest.main()
