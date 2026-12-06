"""layouts.from_export on spec exports in PAR layout: specs.zip + export.json + a minimal manifest."""
import json
import unittest

from tests.helpers import DS_DEF, TABLE_DEF, fixture_specs
from jdekit import api
from jdekit.par import Entry, read, zip_bytes
from jdekit.specs import FixtureSpecs

ROW = "<?xml version='1.0' encoding='UTF-8'?><table name=\"{t}\"><row>{cols}</row></table>"


def row(t, **cols):
    return ROW.format(t=t, cols="".join(f'<col name="{k}">{v}</col>' for k, v in cols.items())).encode()


def export(obj, otype, specs: dict, extra: dict | None = None) -> bytes:
    """An export as the spec exporter writes it (no F9860 / F9861)."""
    inner = zip_bytes([Entry(n, d, None, b"") for n, d in sorted(specs.items())])
    members = [Entry("specs.zip", inner)] + [Entry(n, d) for n, d in sorted((extra or {}).items())]
    members += [Entry("export.json", json.dumps({"object": obj, "type": otype}).encode()),
                Entry("manifest.xml", (f"<?xml version='1.0' encoding='UTF-16' ?><manifest><omw><omwObject "
                                       f"id='{obj}' type='{otype}'/></omw></manifest>\n").encode("utf-16"))]
    return zip_bytes(members)


class LayoutTests(unittest.TestCase):
    def test_table_rows_without_namespace(self):
        specs = {
            "DDTABL/F55DEMO3.xml": row("F98710", THOBNM="F55DEMO3"),
            "DDCLMN/F55DEMO3.MCU.xml": row("F98711", TDOBNM="F55DEMO3", TDOBND="MCU", TDSQLC="D3MCU", TDPSEQ="2"),
            "DDCLMN/F55DEMO3.AMT.xml": row("F98711", TDOBNM="F55DEMO3", TDOBND="AMT", TDSQLC="D3AMT", TDPSEQ="3"),
            "DDCLMN/F55DEMO3.CO.xml": row("F98711", TDOBNM="F55DEMO3", TDOBND="CO", TDSQLC="D3CO", TDPSEQ="1"),
            "DDKEYH/F55DEMO3.1.xml": row("F98712", TPOBNM="F55DEMO3", TPINID="1", TPDESC="Primary", TPPRMF="1",
                                         TPUNIQ="1"),
            "DDKEYH/F55DEMO3.2.xml": row("F98712", TPOBNM="F55DEMO3", TPINID="2", TPDESC="ByAmount", TPPRMF="0",
                                         TPUNIQ="0"),
            "DDKEYD/F55DEMO3.1.MCU.xml": row("F98713", TLOBNM="F55DEMO3", TLINID="1", TLOBND="MCU", TLCMPI="2",
                                             TLSRTO="A"),
            "DDKEYD/F55DEMO3.1.CO.xml": row("F98713", TLOBNM="F55DEMO3", TLINID="1", TLOBND="CO", TLCMPI="1",
                                            TLSRTO="A"),
            "DDKEYD/F55DEMO3.2.AMT.xml": row("F98713", TLOBNM="F55DEMO3", TLINID="2", TLOBND="AMT", TLCMPI="1",
                                             TLSRTO="D")}
        dd = fixture_specs().dd
        out = api.layouts_from_export(export("F55DEMO3", "TBLE", specs), dd)
        t = out["tables"]["F55DEMO3"]
        self.assertEqual(t["prefix"], "D3")
        self.assertEqual([(c["alias"], c["seq"], c["type"], c["length"]) for c in t["columns"]],
                         [("CO", 0, "String", 5), ("MCU", 1, "String", 12), ("AMT", 2, "MathNumeric", 15)])
        self.assertEqual(t["indexes"], {1: ["CO", "MCU"], 2: ["AMT D"]})
        self.assertEqual(t["primary_index"], 1)
        # usable as a provider shape: Table I/O compiles against it
        prov = FixtureSpecs({"tables": out["tables"], "dd": {}})
        from jdekit import er
        x = er.compile_lines(['F55DEMO3.Delete(1) "00001" = CO, "1" = MCU'], er.new_context(prov))[0]
        self.assertIn('page="2" displaySeq="1"', x)
        # without a data dictionary the types stay open
        open_t = api.layouts_from_export(export("F55DEMO3", "TBLE", specs))["tables"]["F55DEMO3"]
        self.assertIsNone(open_t["columns"][0]["type"])

    def test_generated_pars_read_back(self):
        specs = fixture_specs()
        t = api.build("table", TABLE_DEF, specs)
        lay = api.layouts_from_export(t.par)["tables"]["F55DEMO1"]     # types from the C header in the PAR
        types = {c["alias"]: (c["type"], c["length"]) for c in lay["columns"]}
        self.assertEqual(types["MCU"], ("String", 12))
        self.assertEqual(types["AMT"][0], "MathNumeric")
        self.assertEqual(types["UPMJ"][0], "JDEDate")
        self.assertEqual(lay["indexes"][2], ["UPMJ D", "MCU"])
        v = api.build("view", {"name": "V55DEMO1", "description": "d", "tables": ["F55DEMO1", "F0006"],
                               "columns": ["F55DEMO1.MCU", "F0006.CO"],
                               "joins": [{"left": "F55DEMO1.MCU", "right": "F0006.MCU"}],
                               "new_objects": {"tables": [TABLE_DEF]}}, specs)
        vl = api.layouts_from_export(v.par, specs.dd)["views"]["V55DEMO1"]
        self.assertEqual(vl["primary_table"], "F55DEMO1")
        self.assertEqual(vl["primary_keys"], ["MCU"])
        self.assertEqual([(c["table"], c["alias"], c["type"]) for c in vl["columns"]],
                         [("F55DEMO1", "MCU", "String"), ("F0006", "CO", "String")])
        self.assertEqual(vl["joins"], [{"left": "F55DEMO1.MCU", "right": "F0006.MCU", "type": "simple"}])
        d = api.build("dstr", DS_DEF, specs)
        dl = api.layouts_from_export(d.par)["ds"]["D55DEMO1"]
        self.assertEqual([(m["name"], m["alias"], m["item_id"], m["type"], m["length"], m["io"], m["required"])
                          for m in dl["members"]],
                         [("szCostCenter", "MCU", 1, "String", 12, "IN", True),
                          ("szDescription001", "DL01", 2, "String", 30, "OUT", False),
                          ("cErrorFlag", "EV01", 3, "Char", None, "OUT", False)])
        self.assertEqual(dl["type"], "BSFN")

    def test_view_and_ds_without_namespace(self):
        bv = ('<BSVW szView="V55DEMO4" nType="2" szTable="F0006"><Bob_TableCollection><Bob_Table idPrimaryIndex="2" '
              'szTable="F0006"/></Bob_TableCollection><DbrefCollection><Dbref szTable="F0006" szDict="CO"/>'
              '<Dbref szTable="F0006" szDict="MCU"/></DbrefCollection><Bob_ColumnCollection>'
              '<Bob_Column nSeq="1" szTable="F0006" szDict="MCU"/><Bob_Column iFlags="1" nSeq="0" szTable="F0006" '
              'szDict="CO"/><Bob_Column nSeq="65535" szTable="F0006" szDict="AN8"/></Bob_ColumnCollection></BSVW>')
        ds = ('<DSTemplate DsTemplateName="R55DEMO4" TemplateType="RDA"><DSTemplateDetails>'
              '<DSTemplateDetail ItemID="2" DisplaySequence="1" DDAlias="AN8" FieldName="mnAddressNumber" '
              'LengthInVersData="50"/><DSTemplateDetail ItemID="1" DisplaySequence="0" DDAlias="CO" '
              'FieldName="szCompany" LengthInVersData="12"/></DSTemplateDetails></DSTemplate>')
        out = api.layouts_from_export(export("V55DEMO4", "BSVW", {"BUSVIEW/V55DEMO4.xml": bv.encode(),
                                                                  "DSTMPL/R55DEMO4.xml": ds.encode()}))
        v = out["views"]["V55DEMO4"]
        self.assertTrue(v["distinct"])
        self.assertEqual([c["alias"] for c in v["columns"]], ["CO", "MCU", "AN8"])
        self.assertTrue(v["columns"][2].get("hidden"))
        self.assertEqual(v["primary_keys"], ["CO", "MCU"])
        d = out["ds"]["R55DEMO4"]
        self.assertEqual([(m["item_id"], m["name"], m["type"], m["length"]) for m in d["members"]],
                         [(1, "szCompany", "String", 5), (2, "mnAddressNumber", "MathNumeric", None)])
        self.assertEqual(read(export("V55DEMO4", "BSVW", {})).object, "V55DEMO4")


if __name__ == "__main__":
    unittest.main()
