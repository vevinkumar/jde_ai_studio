import base64
import copy
import datetime as dt
import io
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock

from tests.helpers import FIXTURES
from jdekit import api, read
from jdekit.errors import BuildError
from jdekit.par import NS, read as read_par
from jdekit.specs import FixtureSpecs

FIXED = dt.datetime(2026, 12, 1, 10, 30, 0)


def specs() -> FixtureSpecs:
    return FixtureSpecs(json.loads((FIXTURES / "appl_specs.json").read_text(encoding="utf-8")))


def demo() -> dict:
    return json.loads((FIXTURES / "appl_demo.json").read_text(encoding="utf-8"))


def fixed_clock():
    """Patch the build clock (zip dates, object librarian dates, criteria dates)."""
    return mock.patch("jdekit.par.clock", lambda: FIXED)


def build(kind: str, defn: dict, sp=None) -> api.BuildResult:
    with fixed_clock(), mock.patch("jdekit.builders.appl.clock", lambda: FIXED), \
            mock.patch("jdekit.builders.appl_patch.clock", lambda: FIXED), \
            mock.patch("jdekit.builders.version.clock", lambda: FIXED):
        return api.build(kind, defn, sp or specs())


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def spec_texts(par: bytes) -> dict:
    p = read_par(par)
    return {n: d.decode("utf-8") for n, d in p.specs.items()}


def record(xml: str) -> ET.Element:
    return ET.fromstring(xml.encode("utf-8")).find(f"{NS}FDARecord")[0]


class ApplBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = build("appl", demo())
        cls.files = spec_texts(cls.res.par)
        cls.par = read_par(cls.res.par)

    def fda(self, key: str) -> ET.Element:
        return record(self.files[f"FDASPEC/P55DEMO1.{key}.xml"])

    def test_result(self):
        r = self.res
        self.assertEqual((r.kind, r.object, r.omw_type), ("appl", "P55DEMO1", "APPL"))
        self.assertEqual(r.warnings, [])
        self.assertIn("12 form(s)", r.summary[0])
        self.assertFalse(r.needs_build)

    def test_par_members(self):
        z = zipfile.ZipFile(io.BytesIO(self.res.par))
        self.assertEqual(z.namelist(), ["specs.zip", "F9860.xml", "F9861.xml", "F9865.xml", "manifest.xml"])
        self.assertTrue(all(i.date_time == (2026, 12, 1, 10, 30, 0) for i in z.infolist()))
        man = z.read("manifest.xml")
        self.assertTrue(man.startswith(b"\xff\xfe"))
        text = man.decode("utf-16")
        self.assertIn("id='P55DEMO1' type='APPL'", text)
        self.assertIn("file='APPL_P55DEMO1_60_99.par'", text)
        self.assertIn("<file filename='F9865.xml' id='F9865.xml'/>", text)
        self.assertFalse(text.endswith("\n"))
        inner = zipfile.ZipFile(io.BytesIO(z.read("specs.zip")))
        names = inner.namelist()
        self.assertEqual(names, sorted(names))
        for info in inner.infolist():
            if info.filename.startswith("GBRSPEC/"):
                root = ET.fromstring(inner.read(info))
                self.assertEqual(info.comment, str(len(root)).encode())

    def test_object_librarian_rows(self):
        f9860 = self.par.text("F9860.xml")
        for col, value in (("SIOBNM", "P55DEMO1  "), ("SIFUNO", "APPL"), ("SIANSIF", "W"), ("SIPID", "P98220W"),
                           ("SIMID1", "T55DEMO1  "), ("SISY", "55  "), ("SIUSER", "DEMO"), ("SIUPMJ", "126335")):
            self.assertIn(f'<col name="{col}">{value}</col>', f9860)
        f9861 = self.par.text("F9861.xml")
        self.assertIn('<col name="SIPID">P98220W</col>', f9861)
        self.assertIn('<col name="SIMODCMT">PRJ100_01</col>', f9861)
        rows = re.findall(r"<row>.*?</row>", self.par.text("F9865.xml"))
        self.assertEqual(len(rows), 12)
        self.assertIn('<col name="SWFMNM">W55DEMO1A</col>', rows[0])
        self.assertIn('<col name="SWENTRYPT">1</col>', rows[0])
        self.assertIn('<col name="SWMD">Work With Demo Rows</col>', rows[0])
        self.assertIn('<col name="SWFMPT">RE</col>', rows[9])
        self.assertTrue(all('<col name="SWENTRYPT">0</col>' in r for r in rows[1:]))
        ids = [re.search(r'SWHELPID1">(\d+)<', r).group(1) for r in rows]
        self.assertTrue(all(len(i) == 10 for i in ids))

    def test_form_records(self):
        types = {"W55DEMO1A": ("FIND_BROWSE", "V55DEMO1"), "W55DEMO1B": ("FIX_INSPECT", "V55DEMO1"),
                 "W55DEMO1C": ("HEADERLESS_DETAIL", "V55DEMO1"), "W55DEMO1D": ("HEADER_DETAIL", "V55DEMO1"),
                 "W55DEMO1E": ("SEARCH_SELECT", "V55DEMO1"), "W55DEMO1F": ("MESSAGE_FORM", None),
                 "W55DEMO1G": ("POWER_BROWSE", "V55DEMO1"), "W55DEMO1H": ("POWER_EDIT", None),
                 "W55DEMO1J": ("PARENT_CHILD_BROWSE", "V0010A")}
        for form, (ftype, view) in types.items():
            el = self.fda(f"2.{form}.0.0.0")
            self.assertEqual(el.get("FormType"), ftype, form)
            self.assertEqual(el.get("BusinessViewName"), view, form)
        self.assertEqual(self.fda("2.W55DEMO1H.0.0.0").get("CGStyle"), "15")      # power edit without view
        self.assertEqual(self.fda("2.W55DEMO1C.0.0.0").get("CGStyle"), "5")
        self.assertEqual(self.fda("2.W55DEMO1B.0.0.0").get("CGStyle"), "32")      # end_on_add
        # media object detail structure: 0x1F0000 | 0x400000
        self.assertEqual(int(self.fda("2.W55DEMO1A.0.0.0").get("CGStyle")), 0x5F0000)
        sub = self.fda("17.S55DEMO1B.0.0.0")
        self.assertEqual(sub.get("StateFlags"), "96")
        self.assertIsNone(self.fda("17.S55DEMO1A.0.0.0").get("StateFlags"))
        self.assertEqual(sub.get("DSTemplateName"), "S55DEMO1B")
        app = self.fda("1..0.0.0")
        self.assertEqual(app.get("ProcessingOptionTemplate"), "T55DEMO1")
        self.assertIn('ProcessingOptionTemplateName="T55DEMO1"', self.files["SVRHDR/P55DEMO1.xml"])
        self.assertIn('IsEntryPoint="true"', self.files["SVRDTL/P55DEMO1.W55DEMO1A.xml"])
        self.assertNotIn("IsEntryPoint", self.files["SVRDTL/P55DEMO1.W55DEMO1B.xml"])
        self.assertIn('FormInterconnectTemplateName="W55DEMO1B"', self.files["SVRDTL/P55DEMO1.W55DEMO1B.xml"])
        self.assertNotIn("FormInterconnectTemplateName", self.files["SVRDTL/P55DEMO1.S55DEMO1A.xml"])

    def test_texts(self):
        app = self.fda("1..0.0.0")
        nxt = int(app.get("NextTextId"))
        tids = {int(re.search(r"\.(\d+)\.  \.xml$", n).group(1)) for n in self.files if n.startswith("FDATEXT/")}
        self.assertEqual(min(tids), 2000)
        self.assertLess(max(tids), nxt)
        self.assertEqual(ET.fromstring(self.files["FDATEXT/P55DEMO1.2000.  .xml"]).text,
                         "Demo Rows - multi-form application")
        title = self.fda("2.W55DEMO1A.0.0.0").get("FormTitleId")
        self.assertEqual(ET.fromstring(self.files[f"FDATEXT/P55DEMO1.{title}.  .xml"]).text, "Work With Demo Rows")
        # every text id used by a record is below NextTextId
        used = {int(v) for x in self.files.values() for v in re.findall(r'\s(?:TextId|FormTitleId|ColumnTitleId|TabPageTitleId|ValueText|ControlValue)="(\d+)"', x)}
        self.assertLess(max(used), nxt)

    def test_hyper_items(self):
        items = {n: record(x) for n, x in self.files.items() if n.startswith("FDASPEC/P55DEMO1.9.W55DEMO1A.")}
        by_seq = {int(e.get("ItemSequence")): e for e in items.values()}
        self.assertEqual(by_seq[1].get("CommandId"), "200")          # File menu header
        self.assertEqual(by_seq[2].get("CommandId"), "1")            # Select
        self.assertEqual(by_seq[2].get("StyleFlags"), str(0x100C10 | 0x20))
        headers = [e for e in items.values() if e.get("StyleFlags") == "1"]
        self.assertEqual(len(headers), 2)                            # &Form and &Row groups
        exits = [e for e in items.values() if e.get("Flags") == "14336"]
        self.assertEqual(len(exits), 3)
        self.assertTrue(all(n.split(".")[-3] == "0" for n in items))  # category 0 in every key

    def test_controls(self):
        ctls = [record(x) for n, x in self.files.items() if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1B.")]
        tags = [e.tag.split("}")[1] for e in ctls]
        self.assertEqual(tags.count("FDACheckBoxControl"), 1)
        self.assertEqual(tags.count("FDARadioButtonControl"), 2)
        combos = [e for e in ctls if e.get("ControlType") == "COMBOBOX"]
        self.assertEqual(len(combos), 2)
        udc = next(e for e in combos if e.get("CGStyle") == "8192")
        self.assertIn('szAS400EditRule="UDC"', ET.tostring(udc, encoding="unicode"))
        self.assertTrue(any(e.get("ControlType") == "TAB" for e in ctls))
        self.assertTrue(any(e.get("ControlType") == "TEXTVAR" for e in ctls))
        req = next(e for e in ctls if e.tag.endswith("FDAEditControl") and e.get("CGStyle") == "4")
        self.assertEqual(int(req.get("StandardFlags")), 0x3800 | 1)           # no_edit_rule
        pages = [n for n in self.files if n.startswith("FDASPEC/P55DEMO1.13.W55DEMO1B.")]
        self.assertEqual(len(pages), 2)
        children = [n for n in self.files if n.startswith("FDASPEC/P55DEMO1.14.W55DEMO1B.")]
        self.assertEqual(len(children), 6)                                   # 3 edits + 3 labels
        # filter edit with description static and compare style
        fctl = [record(x) for n, x in self.files.items() if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1A.")]
        edit = next(e for e in fctl if e.tag.endswith("FDAEditControl"))
        self.assertEqual(edit.get("CompareStyle"), "EQ")
        self.assertIsNotNone(edit.get("AssocDescId"))
        box = next(e for e in fctl if e.get("ControlType") == "GROUPBOX")
        self.assertEqual(box.get("Height"), "30")
        radio = [record(x) for n, x in self.files.items() if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1C.")
                 and "FDARadioButtonControl" in x]
        self.assertEqual([r.get("CompareStyle") for r in radio], [None, "EQ"])           # "All" + valued

    def test_grid_and_columns(self):
        grid = next(record(x) for n, x in self.files.items()
                    if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1J.") and "FDAGridControl" in x)
        self.assertEqual(grid.get("ControlType"), "PC")
        self.assertEqual(grid.get("WindowItemId"), "967")
        self.assertEqual(int(grid.get("CGStyle")), 4 | 0x70000)                         # show_grid listed
        tree = record(self.files["FDASPEC/P55DEMO1.5.W55DEMO1J.1.0.1.xml"])
        self.assertEqual(int(tree.get("Flags")), 2147497984 | 0xC0)
        hd = next(record(x) for n, x in self.files.items()
                  if n.startswith("FDASPEC/P55DEMO1.3.W55DEMO1D.") and "FDAGridControl" in x)
        self.assertEqual(hd.get("NumberJoinColumns"), "1")
        self.assertEqual(hd.get("BusinessViewName"), "V55DEMO2")
        cols = {int(record(x).get("SequenceNumber")): record(x) for n, x in self.files.items()
                if n.startswith("FDASPEC/P55DEMO1.5.W55DEMO1A.")}
        self.assertEqual(cols[3].get("InputCapable"), "false")                           # hyperlink
        self.assertEqual(int(cols[3].get("Flags")), 14336 | 0x04800000)
        self.assertEqual(cols[4].get("CgStyle"), "65536")
        self.assertIsNotNone(cols[4].get("ValueText"))
        self.assertEqual(cols[5].get("CgStyle"), "4096")
        self.assertEqual(cols[6].get("Flags"), "143360")                                 # hidden
        self.assertIsNone(cols[6].get("Visible"))
        self.assertEqual(cols[7].get("Flags"), "2147497984")                             # non-database
        sub_col = record(self.files["FDASPEC/P55DEMO1.5.S55DEMO1A.20.0.1.xml"])     # subform grid = object 20
        self.assertEqual(sub_col.get("GridID"), "20")
        self.assertGreater(int(sub_col.get("ObjectID")), 20)

    def test_interconnect(self):
        ds = ET.fromstring(self.files["DSTMPL/W55DEMO1B.xml"])
        self.assertEqual(ds.get("TemplateType"), "FORM")
        self.assertEqual(ds.get("ShortTemplateName"), "FI W55DEMO1B")
        self.assertEqual(ds.get("LengthInVersData"), "26")
        ext = self.files["FDASPEC/P55DEMO1.8.W55DEMO1B.0.272.0.xml"]
        self.assertIn('<DSOBJBSTableColumn szView="V55DEMO1"><et:Dbref szTable="F55DEMO1" szDict="MCU"/>', ext)
        sub = ET.fromstring(self.files["DSTMPL/S55DEMO1A.xml"])
        self.assertEqual(sub.get("TemplateType"), "SUBFORM")
        self.assertIsNone(sub.get("LengthInVersData"))
        self.assertNotIn("FDASPEC/P55DEMO1.8.S55DEMO1A.0.272.0.xml", self.files)
        msg = ET.fromstring(self.files["DSTMPL/W55DEMO1F.xml"])
        self.assertEqual(msg[0][0].get("LengthInVersData"), "2")
        maps = [n for n in self.files if ".0.32771." in n]
        self.assertEqual(len(maps), 3)
        g = self.files["FDASPEC/P55DEMO1.8.W55DEMO1G.0.32771.8.xml"]
        self.assertIn('ChildSubformProxyId="8"', g)
        self.assertIn('<DSOBJMember szTmplName="S55DEMO1A" idItem="1"/>', g)
        proxies = [record(x) for n, x in self.files.items() if "FDASubFormProxy" in x]
        self.assertEqual(sorted((p.get("SubFormProxyName"), p.get("StandardFlags"), p.get("ControlType"))
                                for p in proxies),
                         [("S55DEMO1A", "14339", None), ("S55DEMO1B", "14337", "SUBFORMPROXYALIAS"),
                          ("S55DEMO1C", "14339", None)])

    def test_event_rules(self):
        links = {n: ET.fromstring(x) for n, x in self.files.items() if n.startswith("GBRLINK/")}
        specs_ = {n for n in self.files if n.startswith("GBRSPEC/")}
        self.assertEqual(len(links), len(specs_))
        for n, ln in links.items():
            self.assertIn(f"GBRSPEC/{ln.get('EventSpecKey')}.xml", specs_)
            self.assertEqual(ln.get("ProductType"), "FDA")
        self.assertIn("GBRLINK/1.P55DEMO1..W55DEMO1A.0.65535.xml", links)
        self.assertIn("GBRLINK/1.P55DEMO1..W55DEMO1J.1.9797.xml", links)                 # tree_node_is_expanding
        self.assertIn("GBRLINK/1.P55DEMO1..W55DEMO1A.1.1596.xml", links)                 # row_is_selected
        self.assertIn("GBRLINK/1.P55DEMO1..W55DEMO1A.0.1575.xml", links)                 # media_object_detail
        sel = self.files[f"GBRSPEC/{links['GBRLINK/1.P55DEMO1..W55DEMO1A.4.0.xml'].get('EventSpecKey')}.xml"]
        self.assertIn('<GBRFI versionDesc="Undefined" applicationName="P55DEMO1" tmplName="W55DEMO1B" '
                      'formName="W55DEMO1B"><ERPARAM idItem="1" idType="String" wCopyWord="IN">', sel)
        desc = read.describe(self.res.par)
        rules = desc["event_rules"]
        self.assertIn("Notify Child(FC Lines)", rules)
        self.assertIn("Insert Grid Buffer Row", rules)
        self.assertIn("Call Form(P55DEMO9, W55DEMO9A)", rules)                       # other application (ds layout)
        self.assertEqual(desc["type"], "APPL")
        self.assertEqual(len(desc["forms"]), 12)

    def test_reproducible_layout(self):
        again = spec_texts(build("appl", demo()).par)

        def strip(fs):
            g = lambda s: re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "G", s)  # noqa: E731
            plain = {n: x for n, x in fs.items() if not n.startswith(("GBRSPEC/", "GBRLINK/"))}
            rules = sorted(g(x) for n, x in fs.items() if n.startswith(("GBRSPEC/", "GBRLINK/")))
            return plain, rules
        self.assertEqual(strip(again), strip(self.files))


class ApplDefinitionErrors(unittest.TestCase):
    def assertFails(self, msg: str, change):
        d = demo()
        change(d)
        with self.assertRaisesRegex(BuildError, msg):
            build("appl", d)

    def form(self, d, name):
        return next(f for f in d["forms"] if f["name"] == name)

    def test_errors(self):
        self.assertFails("name 'X1'", lambda d: d.update(name="X1"))
        self.assertFails("description max 60", lambda d: d.update(description="x" * 61))
        self.assertFails("forms are required", lambda d: d.update(forms=[]))
        self.assertFails("duplicate form names", lambda d: d["forms"].append(copy.deepcopy(d["forms"][1])))
        self.assertFails("unknown form type", lambda d: self.form(d, "W55DEMO1C").update(type="wizard"))
        self.assertFails("entry\\) form cannot be a subform", lambda d: d["forms"].insert(0, d["forms"].pop(7)))
        self.assertFails("needs a business view", lambda d: self.form(d, "W55DEMO1C").pop("view"))
        self.assertFails("not available on a", lambda d: self.form(d, "W55DEMO1E").update(buttons=["Add"]))
        self.assertFails("filters is not supported", lambda d: self.form(d, "W55DEMO1B").update(filters=[{}]))
        self.assertFails("not a column of V55DEMO1",
                         lambda d: self.form(d, "W55DEMO1C")["columns"].append({"table": "F0010", "dd": "NAME"}))
        self.assertFails("exactly one column", lambda d: self.form(d, "W55DEMO1J")["columns"][0].pop("tree"))
        self.assertFails("only valid on a parent_child",
                         lambda d: self.form(d, "W55DEMO1C").update(tree_options=["move"]))
        self.assertFails("combo box cannot be a filter",
                         lambda d: self.form(d, "W55DEMO1C")["filters"][0].update(control="combo"))
        self.assertFails("unknown object FC Nope",
                         lambda d: self.form(d, "W55DEMO1C").update(object_events={"FC Nope": {}}))
        self.assertFails("unsupported event control_is_exited",
                         lambda d: self.form(d, "W55DEMO1B")["object_events"].update(
                             {"FC Flag": {"control_is_exited": []}}))
        self.assertFails("unsupported form event",
                         lambda d: self.form(d, "W55DEMO1C")["events"].update(on_magic=[]))
        self.assertFails("has no member szNope",
                         lambda d: self.form(d, "W55DEMO1E")["object_events"]["HC Select"].update(
                             button_clicked=["Call Form(P55DEMO1, W55DEMO1B) GC BusinessUnit -> szNope"]))
        self.assertFails("no interconnect layout",
                         lambda d: self.form(d, "W55DEMO1E")["object_events"]["HC Select"].update(
                             button_clicked=["Call Form(P55DEMO7, W55DEMO7A)"]))
        self.assertFails("must contain the header key",
                         lambda d: self.form(d, "W55DEMO1D").update(grid_view="V0010A", columns=[
                             {"table": "F0010", "dd": "CO"}]))
        self.assertFails("is not a subform form",
                         lambda d: self.form(d, "W55DEMO1G")["subforms"][0].update(form="S55DEMO1X"))
        self.assertFails("has no member szNope",
                         lambda d: self.form(d, "W55DEMO1G")["subforms"][0].update(map=["VA frm_MCU -> szNope"]))
        self.assertFails("unknown key\\(s\\) colums", lambda d: self.form(d, "W55DEMO1C").update(colums=[]))
        self.assertFails("duplicate control name",
                         lambda d: self.form(d, "W55DEMO1C")["filters"].append(
                             {"name": "Company_CO", "table": "F55DEMO1", "dd": "MCU"}))
        self.assertFails("must look like T55DEMO1", lambda d: d.update(po_template="X1"))
        self.assertFails("a hyperlink column cannot be input capable",
                         lambda d: self.form(d, "W55DEMO1A")["columns"][2].update(input=True))

    def test_call_targets_and_new_objects(self):
        d = demo()
        f = next(x for x in d["forms"] if x["name"] == "W55DEMO1E")
        f["object_events"]["HC Select"]["button_clicked"].append("Call Form(P55DEMO7, W55DEMO7A) GC Line -> mnLine")
        f["columns"].append({"table": "F55DEMO3", "dd": "LNID", "name": "Line"})
        f["view"] = "V55DEMO3"
        f["filters"][0]["table"] = "F55DEMO3"
        f["columns"] = [{"table": "F55DEMO3", "dd": c, "name": n} for c, n in
                        (("MCU", "BusinessUnit"), ("DL01", "Description"), ("LNID", "Line"))]
        d["call_targets"] = {"W55DEMO7A": [{"field": "mnLine", "dd": "LNID"}]}
        d["new_objects"] = {
            "tables": [{"name": "F55DEMO3", "description": "Demo 3", "prefix": "D3",
                        "columns": [{"dd": "MCU"}, {"dd": "CO"}, {"dd": "DL01"}, {"dd": "LNID"}],
                        "indexes": [{"name": "Key", "primary": True, "keys": ["MCU", "LNID"]}]}],
            "views": [{"name": "V55DEMO3", "description": "Demo 3", "tables": ["F55DEMO3"],
                       "columns": ["F55DEMO3.MCU", "F55DEMO3.CO", "F55DEMO3.DL01", "F55DEMO3.LNID"]}]}
        res = build("appl", d)
        rules = read.describe(res.par)["event_rules"]
        self.assertIn("Call Form(P55DEMO7, W55DEMO7A)", rules)
        files = spec_texts(res.par)
        self.assertIn('ERPARAM idItem="1" idType="MathNumeric" wCopyWord="IN"', "".join(
            x for n, x in files.items() if n.startswith("GBRSPEC/")))

    def test_single_form_format(self):
        d = {"name": "P55DEMO5", "description": "Single form",
             "form": {"name": "W55DEMO5A", "title": "Work With Companies", "view": "V0010A",
                      "columns": [{"table": "F0010", "dd": "CO"}, {"table": "F0010", "dd": "NAME"}]}}
        res = build("appl", d)
        files = spec_texts(res.par)
        self.assertEqual(record(files["FDASPEC/P55DEMO5.2.W55DEMO5A.0.0.0.xml"]).get("FormType"), "FIND_BROWSE")
        self.assertNotIn("ProcessingOptionTemplate", files["FDASPEC/P55DEMO5.1..0.0.0.xml"])
        self.assertIn('<col name="SIMID1">          </col>', read_par(res.par).text("F9860.xml"))

    def test_grid_lint_warning(self):
        d = demo()
        f = next(x for x in d["forms"] if x["name"] == "W55DEMO1C")
        f["variables"] = [{"name": "frm_Row", "dd": "MATH01"}]
        f["events"]["post_dialog_is_initialized"] = ["VA frm_Row = \"0\"", "Get Grid Row(FC Grid, VA frm_Row)",
                                                      "VA frm_Row = GB Company"]
        res = build("appl", d)
        self.assertTrue(any("numbered from 1" in w for w in res.warnings), res.warnings)


class ApplHelpTests(unittest.TestCase):
    def test_kinds_and_help(self):
        kinds = api.kinds()
        for k in ("appl", "appl_patch", "appl_clone", "appl_version", "ube_version"):
            self.assertIn(k, kinds)
            text = api.definition_help(k)
            self.assertIn("Example", text)
            self.assertIn("55DEMO", text)
        self.assertIn("parent_child", api.definition_help("appl"))


if __name__ == "__main__":
    unittest.main()
