import base64
import datetime as dt
import io
import re
import unittest
import zipfile
from unittest import mock

from tests.helpers import DS_DEF, TABLE_DEF, fixture_specs
from jdekit import api, par
from jdekit.errors import BuildError

FIXED = dt.datetime(2026, 3, 4, 10, 11, 12)


def outer(p: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(p))


def inner(p: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(outer(p).read("specs.zip")))


class Base(unittest.TestCase):
    def setUp(self):
        self.specs = fixture_specs()
        patcher = mock.patch.object(par, "clock", return_value=FIXED)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, kind, defn):
        res = api.build(kind, defn, self.specs)
        v = api.validate(res.par, self.specs)
        self.assertTrue(v["ok"], v["errors"])
        api.describe(res.par)
        return res


class TableTests(Base):
    def test_table(self):
        res = self.build("table", dict(TABLE_DEF, user="demo", workstation="ws1", project="PRJ100_01"))
        self.assertEqual((res.object, res.omw_type), ("F55DEMO1", "TBLE"))
        o = outer(res.par)
        self.assertEqual(o.namelist(), ["include/F55DEMO1.h", "include64/F55DEMO1.h", "specs.zip", "F9860.xml",
                                        "F9861.xml", "manifest.xml"])
        man = o.read("manifest.xml")
        self.assertTrue(man.startswith(b"\xff\xfe"))
        man = man.decode("utf-16")
        self.assertIn("name='TBLE_F55DEMO1_'", man)
        self.assertIn("<file filename='include\\F55DEMO1.h' id='include\\F55DEMO1.h'/>", man)
        self.assertTrue(man.endswith("</manifest>\n"))
        f9860 = o.read("F9860.xml").decode()
        self.assertIn('<col name="SIOBNM">F55DEMO1  </col>', f9860)
        self.assertIn('<col name="SIFUNO">TBLE</col><col name="SIFUNU">2  </col><col name="SIPFX">DM</col>', f9860)
        self.assertIn('<col name="SIPARDLL">JDBTRIG   </col>', f9860)
        self.assertIn('<col name="SIUSER">DEMO</col><col name="SIJOBN">WS1</col>', f9860)
        self.assertIn('<col name="SIUPMJ">126063</col><col name="SIUPMT">101112</col>', f9860)
        self.assertIn('<col name="SIMODCMT">PRJ100_01</col>', o.read("F9861.xml").decode())
        i = inner(res.par)
        names = i.namelist()
        self.assertEqual(names[0], "DDCLMN/F55DEMO1.AMT.xml")
        self.assertEqual(names[-1], "DDTABL/F55DEMO1.xml")
        self.assertIn('<col name="TDSQLC">DMDL01</col><col name="TDPSEQ">2</col>',
                      i.read("DDCLMN/F55DEMO1.DL01.xml").decode())
        self.assertIn('<col name="TLSRTO">D</col>', i.read("DDKEYD/F55DEMO1.2.UPMJ.xml").decode())
        h = o.read("include/F55DEMO1.h").decode()
        self.assertIn("#define ID_F55DEMO1_PRIMARYKEY 1L\r\n", h)
        self.assertIn("  JCHAR          dmmcu[13];                /* 0 to 25 */", h)
        self.assertIn("  MATH_NUMERIC   dmamt;", h)
        self.assertIn("#define ID_F55DEMO1_PRIMARYKEY 1\r\n", o.read("include64/F55DEMO1.h").decode())

    def test_table_errors(self):
        for bad in ({"name": "X55"}, dict(TABLE_DEF, prefix="D"), dict(TABLE_DEF, columns=[{"dd": "NOPE"}]),
                    dict(TABLE_DEF, indexes=[{"name": "Bad Name", "primary": True, "keys": ["MCU"]}]),
                    dict(TABLE_DEF, indexes=[{"name": "A", "keys": ["MCU"]}]),
                    dict(TABLE_DEF, indexes=[{"name": "A", "primary": True, "keys": ["CO"]}])):
            with self.assertRaises(BuildError):
                api.build("table", bad, self.specs)


class ViewTests(Base):
    def test_view_with_new_table(self):
        res = self.build("view", {"name": "V55DEMO1", "description": "Demo", "tables": ["F55DEMO1", "F0006"],
                                  "columns": ["F55DEMO1.MCU", "F55DEMO1.DL01", "F0006.CO", "F0006.MCU"],
                                  "joins": [{"left": "F55DEMO1.MCU", "right": "F0006.MCU", "type": "left"}],
                                  "new_objects": {"tables": [TABLE_DEF]}})
        x = inner(res.par).read("BUSVIEW/V55DEMO1.xml").decode()
        self.assertIn('<Bob_Table idPrimaryIndex="1" szTable="F55DEMO1"/><Bob_Table szTable="F0006"/>', x)
        self.assertIn('<Bob_Column iFlags="1" nSeq="0" szTable="F55DEMO1" szDict="MCU"/>', x)
        self.assertIn('<Bob_Column iFlags="1" nSeq="3" szTable="F0006" szDict="MCU"/>', x)
        self.assertIn('<Bob_Join chType="1" szFTable="F55DEMO1" szFDict="MCU" szPTable="F0006" szPDict="MCU"/>', x)
        h = outer(res.par).read("include/BV55DEMO1.h").decode()
        self.assertIn('/* #define NID_MCU _J("MCU") */', h)       # repeated alias
        self.assertIn("mcmcu[13];", h)

    def test_distinct_picks_index(self):
        res = api.build("view", {"name": "V55DEMO2", "description": "d", "tables": ["F0006"],
                                 "columns": ["F0006.CO", "F0006.MCU"], "distinct": True}, self.specs)
        x = inner(res.par).read("BUSVIEW/V55DEMO2.xml").decode()
        self.assertIn('nType="2"', x)
        self.assertIn('idPrimaryIndex="1"', x)

    def test_view_errors(self):
        for bad in ({"name": "V55X", "description": "d", "tables": ["F0006", "F0010"], "columns": ["F0006.CO"]},
                    {"name": "V55X", "description": "d", "tables": ["F0006"], "columns": ["F0006.NOPE"]},
                    {"name": "V55X", "description": "d", "tables": ["F9999"], "columns": ["F9999.A"]}):
            with self.assertRaises(BuildError):
                api.build("view", bad, self.specs)


class DstrTests(Base):
    def test_bsfn_ds(self):
        res = self.build("dstr", DS_DEF)
        x = inner(res.par).read("DSTMPL/D55DEMO1.xml").decode()
        self.assertIn('TemplateType="BSFN" ShortTemplateName="f() D55DEMO1"', x)
        self.assertIn('<DSTemplateDetail ItemID="1" DisplaySequence="0" CopyWord="EMPTY" DDAlias="MCU" Required="true" '
                      'IOType="IN" FieldName="szCostCenter" LengthInVersData="26"/>', x)
        f9860 = outer(res.par).read("F9860.xml").decode()
        self.assertIn('<col name="SIOLCD04">1   </col>', f9860)
        self.assertIn('<col name="SIGTFFU1">0         </col>', f9860)
        h = res.files["D55DEMO1.h"].decode()
        self.assertIn("typedef struct tagDSD55DEMO1", h)
        self.assertIn("  JCHAR             szCostCenter[13];", h)
        self.assertIn("#define IDERRcErrorFlag_3                         3L", h)

    def test_po_template(self):
        res = self.build("dstr", {"name": "T55DEMO1", "description": "Options", "tab": "Limits",
                                  "items": [{"field": "mnPrintLimit_MATH01", "dd": "MATH01",
                                             "text": ["1. Rows", "   Blank = 50"]},
                                            {"field": "szCompany_CO", "dd": "CO"}]})
        i = inner(res.par)
        self.assertEqual(i.namelist(), ["POTEXT/T55DEMO1.1.0.0..xml", "POTEXT/T55DEMO1.3.0.0..xml",
                                        "DSTMPL/T55DEMO1.xml"])
        self.assertIn("1. Rows&#13;\n   Blank = 50", i.read("POTEXT/T55DEMO1.1.0.0..xml").decode())
        x = i.read("DSTMPL/T55DEMO1.xml").decode()
        self.assertIn('LengthInVersData="62"', x)
        self.assertIn("<DSPageTitles>", x)
        self.assertEqual(res.files, {})

    def test_gt(self):
        res = self.build("gt", {"name": "GT55DEMO1", "description": "att", "items": [{"dd": "MCU"}, {"dd": "DOCO"}]})
        self.assertEqual(res.omw_type, "GT")
        f9860 = outer(res.par).read("F9860.xml").decode()
        self.assertIn('<col name="SIFUNO">GT</col>', f9860)
        self.assertIn('<col name="SIPID">P98220W</col>', f9860)
        self.assertIn("name='GT_GT55DEMO1_'", outer(res.par).read("manifest.xml").decode("utf-16"))

    def test_dstr_errors(self):
        with self.assertRaises(BuildError):
            api.build("dstr", {"name": "T55X", "description": "d", "items": [{"field": "xBad", "dd": "MCU"}]}, self.specs)
        with self.assertRaises(BuildError):
            api.build("dstr", dict(DS_DEF, name="T55X"), self.specs)
        with self.assertRaises(BuildError):
            api.build("dstr", dict(DS_DEF, items=[{"dd": "NOPE"}]), self.specs)


class BsfnNerTests(Base):
    def test_bsfn(self):
        res = self.build("bsfn", {
            "name": "B55DEMO1", "description": "Demo", "parent_dll": "CDEMO", "tables": ["F55DEMO1"],
            "functions": [{"name": "GetDemoStatus", "description": "status", "ds": "D55DEMO1",
                           "body": ["ID idReturn = ER_SUCCESS;", "", "return idReturn;"]}],
            "new_objects": {"data_structures": [DS_DEF]}})
        self.assertTrue(res.needs_build)
        self.assertEqual(sorted(res.files), ["B55DEMO1.c", "B55DEMO1.h"])
        o = outer(res.par)
        self.assertEqual(o.namelist()[:4], ["include/B55DEMO1.h", "source/B55DEMO1.c", "include64/B55DEMO1.h",
                                            "source64/B55DEMO1.c"])
        c = res.files["B55DEMO1.c"].decode()
        self.assertIn("JDEBFRTN (ID) JDEBFWINAPI GetDemoStatus (LPBHVRCOM lpBhvrCom, LPVOID lpVoid, LPDSD55DEMO1 lpDS)", c)
        self.assertIn("   {\r\n   ID idReturn = ER_SUCCESS;\r\n\r\n   return idReturn;\r\n   }\r\n}", c)
        h = res.files["B55DEMO1.h"].decode()
        self.assertIn("#include <f55demo1.h>", h)
        self.assertIn("typedef struct tagDSD55DEMO1", h)
        self.assertIn('szSourceFileName="CDEMO" szAuthor="B55DEMO1"',
                      inner(res.par).read("BUSFUNC/GetDemoStatus.xml").decode())
        self.assertIn('<col name="SIPARDLL">CDEMO     </col>', o.read("F9860.xml").decode())
        self.assertIn("name='BSFN_B55DEMO1'", o.read("manifest.xml").decode("utf-16"))

    def test_bsfn_existing_ds_and_errors(self):
        res = api.build("bsfn", {"name": "B55DEMO2", "description": "d", "parent_dll": "CDEMO",
                                 "functions": [{"name": "Check", "description": "d", "ds": "D0000204",
                                                "body": "return ER_SUCCESS;"}]}, self.specs)
        self.assertIn("Template Name: Validate User Defined Code", res.files["B55DEMO2.h"].decode())
        base = {"name": "B55DEMO2", "description": "d", "functions": [{"name": "Check", "description": "d",
                                                                         "ds": "D0000204", "body": "return 0;"}]}
        with self.assertRaises(BuildError):
            api.build("bsfn", base, self.specs)                                   # no parent_dll
        with self.assertRaises(BuildError):
            api.build("bsfn", dict(base, parent_dll="CDEMO", functions=[dict(base["functions"][0], body="x = 1;")]),
                      self.specs)                                                 # no return

    def test_ner(self):
        res = self.build("ner", {
            "name": "N55DEMO1", "description": "Demo NER", "parent_dll": "CDEMO",
            "functions": [{"name": "GetDemoStatusNER", "description": "x", "ds": "D55DEMO1",
                           "variables": [{"name": "evt_szWork_DL01", "dd": "DL01"}],
                           "er": ['BF cErrorFlag = "0"',
                                  "F55DEMO1.FetchSingle(1) BF szCostCenter = MCU, BF DL01 <- DL01",
                                  "If SV File_IO_Status = CO ERROR", 'BF cErrorFlag = "1"', "End If"]}],
            "new_objects": {"data_structures": [DS_DEF], "tables": [TABLE_DEF]}})
        self.assertTrue(res.needs_build)
        o = outer(res.par)
        self.assertEqual(o.namelist(), ["specs.zip", "F9860.xml", "F9861.xml", "F9862.xml", "F9863.xml",
                                        "manifest.xml"])
        f9860 = o.read("F9860.xml").decode()
        self.assertIn('<col name="SISRCLNG">NER</col>', f9860)
        key = re.search(r'<col name="SIEVSK">([0-9a-f-]{36})</col>', o.read("F9862.xml").decode()).group(1)
        spec = inner(res.par).read(f"GBRSPEC/{key}.xml").decode()
        self.assertRegex(spec, r"<GBREvent/><GBRVAR szVariableName=\"evt_szWork_DL01\"><DSOBJVariable idVariable=\"1\" "
                               r"szDict=\"DL01\" wStyle=\"32\" dataType=\"String\" size=\"30\"/></GBRVAR><GBROPTIONS")
        self.assertIn('<DSOBJMember szTmplName="D55DEMO1" idItem="3"/>', spec)
        d = api.describe(res.par)
        self.assertEqual(d["functions"][0]["function"], "GetDemoStatusNER")
        self.assertIn('BF D55DEMO1#3 = "1"', d["event_rules"])   # members by item id (the DS is not in the PAR)

    def test_client_only_ner(self):
        res = api.build("ner", {"name": "N55DEMO2", "description": "d", "parent_dll": "CDEMO", "client_only": True,
                                "functions": [{"name": "Icon", "description": "d", "ds": "D55DEMO1",
                                               "er": ['Set Grid Cell Icon(flag.png, "Late")']}],
                                "new_objects": {"data_structures": [DS_DEF]}}, self.specs)
        self.assertFalse(res.needs_build)
        self.assertIn('<col name="SIBFLOCN">1</col>', outer(res.par).read("F9860.xml").decode())
        self.assertIn('cSibflocn="1"', inner(res.par).read("BUSFUNC/Icon.xml").decode())


class TerTests(Base):
    AUDIT = "GetAuditInfo(D9800100) TC USER <- USER, TC UPMJ <- DTE, TC UPMT <- TME0, TC JOBN <- JOBN"

    def test_ter_from_definition_and_source(self):
        res = self.build("ter", {"table_definition": TABLE_DEF, "events": {"insert_before": [self.AUDIT]}})
        self.assertEqual((res.object, res.omw_type, res.needs_build), ("F55DEMO1", "TBLE", True))
        i = inner(res.par)
        link = i.read("GBRLINK/4.F55DEMO1...0.3.xml").decode()
        self.assertIn('ProductType="TER" ApplicationID="F55DEMO1" EventID="3"', link)
        key = re.search(r'EventSpecKey="([^"]+)"', link).group(1)
        spec = i.read(f"GBRSPEC/{key}.xml").decode()
        self.assertIn('<DSOBJTableColumn iSeq="4"><et:Dbref szTable="F55DEMO1" szDict="USER"/>', spec)  # 1-based
        self.assertEqual(i.getinfo(f"GBRSPEC/{key}.xml").comment, b"3")
        # again on the result: the existing table event rules are replaced, table rows unchanged
        b64 = base64.b64encode(res.par).decode()
        res2 = api.build("ter", {"source_par_b64": b64, "events": {"update_before": [self.AUDIT]}}, self.specs)
        i2 = inner(res2.par)
        self.assertNotIn("GBRLINK/4.F55DEMO1...0.3.xml", i2.namelist())
        self.assertIn("GBRLINK/4.F55DEMO1...0.4.xml", i2.namelist())
        self.assertEqual(i.read("DDCLMN/F55DEMO1.MCU.xml"), i2.read("DDCLMN/F55DEMO1.MCU.xml"))
        self.assertEqual(i.getinfo("DDCLMN/F55DEMO1.MCU.xml").date_time, i2.getinfo("DDCLMN/F55DEMO1.MCU.xml").date_time)
        self.assertIn("replaced 1 existing", " ".join(res2.summary))
        d = api.describe(res2.par)
        self.assertEqual(d["events"][0]["owner"], "Table")
        self.assertEqual(d["events"][0]["event"], "update_before")

    def test_ter_errors(self):
        with self.assertRaises(BuildError):
            api.build("ter", {"table_definition": TABLE_DEF, "events": {"nope": []}}, self.specs)
        with self.assertRaises(BuildError):
            api.build("ter", {"events": {"insert_before": [self.AUDIT]}}, self.specs)
        with self.assertRaises(BuildError):
            api.build("ter", {"source_par_b64": "!!!", "events": {"insert_before": [self.AUDIT]}}, self.specs)


class HelpTests(unittest.TestCase):
    def test_every_kind_has_help(self):
        kinds = api.kinds()
        for k in ("table", "view", "dstr", "gt", "bsfn", "ner", "ter", "ube", "ube_patch", "ube_clone"):
            self.assertIn(k, kinds)
            h = api.definition_help(k)
            self.assertGreater(len(h), 300, k)
            self.assertIn("55DEMO", h, k)

    def test_missing_key_is_build_error(self):
        with self.assertRaises(BuildError):
            api.build("ube_patch", {"source_par_b64": base64.b64encode(b"x").decode()}, fixture_specs())


if __name__ == "__main__":
    unittest.main()
