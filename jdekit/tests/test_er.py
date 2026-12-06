import re
import unittest
import xml.etree.ElementTree as ET

from tests.helpers import fixture_specs
from jdekit import er
from jdekit.errors import BuildError
from jdekit.par import NS_ATTRS


def ctx(**kw):
    base = dict(view="V0006A", sid=1,
                va={"rpt_mnRows_MATH01": ('<DSOBJVariable idVariable="1" szDict="MATH01" wStyle="4" '
                                          'dataType="MathNumeric" size="15"/>', "MathNumeric"),
                    "rpt_szName_NAME": ('<DSOBJVariable idVariable="2" szDict="NAME" wStyle="4" dataType="String" '
                                        'size="30"/>', "String")},
                bc={("F0006", "CO"): "String", ("F0006", "MCU"): "String", ("F0006", "AN8"): "MathNumeric",
                    ("F0006", "STYL"): "String"},
                rv={"NAME": (7, "String")}, rc={"MCU": (4, "String"), "NAME": (8, "String")},
                rs={"Detail Row": 9})
    base.update(kw)
    return er.new_context(fixture_specs(), **base)


def compile1(line, **kw):
    c = ctx(**kw)
    out = er.compile_lines([line], c)
    assert len(out) == 1
    ET.fromstring(f"<GBRSPEC {NS_ATTRS}>{out[0]}</GBRSPEC>")   # well-formed
    return out[0], c


class OperandTests(unittest.TestCase):
    def test_literals_and_specials(self):
        c = ctx()
        self.assertIn("<LiteralString>x &amp; y</LiteralString>", er.operand('"x & y"', c)[0])
        self.assertIn("! !", er.operand("<Blank>", c)[0])
        self.assertIn("<LiteralInt>0</LiteralInt>", er.operand("<Null>", c)[0])
        self.assertEqual(er.operand("<Null Date>", c)[0], '<DSOBJSpecialValue nType="6"/>')

    def test_system_names_from_catalog(self):
        x, t = er.operand("SV File_IO_Status", ctx())
        self.assertIn("DSOBJSystemVariable", x)
        self.assertIn("DSOBJConstant", er.operand("CO SUCCESS", ctx())[0])
        self.assertEqual(er.operand("SL DateToday", ctx())[1], "JDEDate")
        with self.assertRaises(BuildError) as e:
            er.operand("SL DateTodya", ctx())
        self.assertIn("DateToday", str(e.exception))

    def test_report_operands(self):
        c = ctx()
        self.assertEqual(er.operand("RV NAME", c)[0], '<DSOBJReportVariable idSection="1" idVariable="7"/>')
        self.assertEqual(er.operand("RC MCU", c)[0], '<DSOBJReportConstant idSection="1" idConstant="4"/>')
        with self.assertRaises(BuildError) as e:
            er.operand("RV MCU", c)
        self.assertIn("use RC MCU", str(e.exception))
        x, t = er.operand("BC F0006.AN8", c)
        self.assertEqual(t, "MathNumeric")
        self.assertIn('szView="V0006A"', x)
        with self.assertRaises(BuildError):
            er.operand("VA rpt_nope", c)

    def test_members_need_context(self):
        for tok in ("PO x", "RI x", "BF x", "TC x", "FC x", "GC x", "TV x"):
            with self.assertRaises(BuildError):
                er.operand(tok, ctx())
        c = ctx(po={"name": "T55DEMO9", "items": {"szCompany_CO": (1, "String")}})
        self.assertEqual(er.operand("PO szCompany_CO", c)[0], '<DSOBJMember szTmplName="T55DEMO9" idItem="1"/>')
        c = ctx(tc={"table": "F55DEMO1", "cols": {"USER": (4, "String")}})
        self.assertIn('<DSOBJTableColumn iSeq="4">', er.operand("TC USER", c)[0])


class StatementTests(unittest.TestCase):
    def test_comment_limit(self):
        compile1("// " + "x" * 77)
        with self.assertRaises(BuildError):
            compile1("// " + "x" * 78)

    def test_if_else_nesting(self):
        c = ctx()
        out = er.compile_lines(["If BC F0006.CO = \"00001\" Or BC F0006.CO != <Blank>", "Else", "End If"], c)
        self.assertIn('lpszCritDesc="If BC F0006.CO is equal to &quot;00001&quot; Or BC F0006.CO is not equal to '
                      '&lt;Blank&gt;"', out[0])
        nodes = re.findall(r"<CRE_NODE[^>]*>", out[0])
        self.assertEqual(nodes[0], '<CRE_NODE logicOp="OR" idEVDT="String">')
        self.assertEqual(nodes[1], '<CRE_NODE idEVDT="String" eCompType="NOT_EQ">')
        self.assertEqual(out[1:], ["<GBRElse/>", "<GBREndIf/>"])
        for bad in (["If BC F0006.CO = \"1\""], ["End If"], ["Else"], ["While VA rpt_mnRows_MATH01 < \"5\"", "End If"]):
            with self.assertRaises(BuildError):
                er.compile_lines(bad, ctx())

    def test_while(self):
        out = er.compile_lines(['While VA rpt_mnRows_MATH01 < "5"', "End While"], ctx())
        self.assertIn('type="WHILE"', out[0])
        self.assertIn('eCompType="LE"', out[0])
        self.assertEqual(out[1], "<GBREndWhile/>")

    def test_assignment(self):
        x, c = compile1('VA rpt_szName_NAME = "abc"')
        self.assertTrue(x.startswith('<GBRASSIGN typeEVDT="String" textString="VA rpt_szName_NAME = &quot;abc&quot;">'))
        x, c = compile1("VA rpt_szName_NAME = BC F0006.AN8")
        self.assertTrue(c["warnings"])
        with self.assertRaises(BuildError):
            compile1('SV File_IO_Status = "1"')
        with self.assertRaises(BuildError):
            compile1('BC F0006.CO = "1"')   # BC is read-only outside applications

    def test_expression(self):
        x, _ = compile1("VA rpt_mnRows_MATH01 = VA rpt_mnRows_MATH01 + 1")
        self.assertIn('text="[VA rpt_mnRows_MATH01]+1"', x)
        # arguments stored in reverse order: the literal 1 first, then the variable
        args = re.findall(r"<DSOBJCalcArgument[^>]*>", x)
        self.assertEqual(args, ["<DSOBJCalcArgument>", '<DSOBJCalcArgument idEVDT="MathNumeric">'])
        x, _ = compile1("VA rpt_szName_NAME = concat(rtrim(BC F0006.CO), ', ')")
        self.assertIn("<LiteralString>!, !</LiteralString>", x)      # trailing blank stored between !
        self.assertIn('szOperationType="rtrim"', x)
        self.assertIn("! !", x)                                        # rtrim(x) = rtrim(x, ' ')
        x, _ = compile1("VA rpt_mnRows_MATH01 = (VA rpt_mnRows_MATH01)")
        self.assertIn('szOperationType="="', x)
        for bad in ("VA rpt_mnRows_MATH01 = nosuch(1)", "VA rpt_mnRows_MATH01 = round(1)",
                    "VA rpt_mnRows_MATH01 = (1 + 2", "VA rpt_mnRows_MATH01 = 1 + <Null>"):
            with self.assertRaises(BuildError):
                compile1(bad)

    def test_table_io(self):
        x, c = compile1("F0010.FetchSingle(1) BC F0006.CO = CO, VA rpt_szName_NAME <- NAME")
        self.assertTrue(x.startswith('<GBRFileIOOp operation="FETCH_SINGLE" indexId="1"><DSOBJFileIO nType="Table" '
                                     'Name="F0010"/>'))
        self.assertIn('<DSItem itemId="0" page="1" copyWord="EQUAL" dictionaryId="CO"', x)   # first key: no displaySeq
        self.assertIn('page="1" displaySeq="-1" copyWord="OUT"', x)
        self.assertIn('<DSOBJTableColumn iSeq="1"><et:Dbref szTable="F0010" szDict="NAME"/>', x)
        x, c = compile1("F0006.FetchSingle(2) BC F0006.CO = CO, BC F0006.MCU = MCU, VA rpt_szName_NAME <- DL01")
        self.assertIn('page="2" displaySeq="1" copyWord="EQUAL" dictionaryId="MCU"', x)
        # params ordered by column sequence: MCU (0), DL01 (2), CO (3)
        self.assertLess(x.index('szDict="MCU"/></DSOBJTableColumn>'), x.index('szDict="CO"/></DSOBJTableColumn>'))
        with self.assertRaises(BuildError):
            compile1("F0010.FetchSingle(1) VA rpt_szName_NAME <- NAME")      # no key
        with self.assertRaises(BuildError):
            compile1("F0010.FetchSingle(1) BC F0006.CO = NAME")               # not a key
        with self.assertRaises(BuildError):
            compile1("F0010.FetchSingle(3) BC F0006.CO = CO")                 # no index 3
        with self.assertRaises(BuildError):
            compile1('F0010.FetchSingle(1) BC F0006.CO = CO, "x" <- NAME')    # fetch into a literal
        x, c = compile1('F0010.Insert() "00001" -> CO')
        self.assertIn('operation="INSERT" indexId="1"', x)
        x, c = compile1("F0010.Insert() VA rpt_szName_NAME -> NAME")
        self.assertTrue(any("without key" in w for w in c["warnings"]))
        x, _ = compile1("F0010.SelectAll()")
        self.assertIn('operation="SELECT_ALL"><DSOBJFileIO nType="Table" Name="F0010"/><GBRParam idEVDT="NoType">', x)

    def test_bsfn_call(self):
        x, c = compile1('F0004ValidateUDCValue(D0000204) "00" -> SY, "MC" -> szRecordTypeCode, BC F0006.STYL -> KY, '
                        "VA rpt_szName_NAME <- EV01")
        self.assertTrue(x.startswith('<GBRBF szFuncName="F0004ValidateUDCValue" szTmplName="D0000204">'))
        self.assertIn('<ERPARAM idItem="2" idType="String" wCopyWord="IN">', x)
        self.assertIn('<ERPARAM idItem="4" idType="Char" wCopyWord="OUT">', x)
        self.assertTrue(c["warnings"])           # String variable into a Char member
        with self.assertRaises(BuildError):
            compile1('F0004ValidateUDCValue(D0000204) "00" -> NOPE')
        with self.assertRaises(BuildError):
            compile1('F0004ValidateUDCValue(D0000204) "00" <- SY')     # a literal cannot receive a value
        with self.assertRaises(BuildError):
            compile1('GetThing(D55NONE) "00" -> SY')                    # no layout

    def test_report_call(self):
        x, _ = compile1('Call Report(R55DEMO2, ZJDE0001, Async) "1" -> szCo_CO',
                        call_targets={"R55DEMO2": [{"field": "szCo_CO", "dd": "CO", "size": 5}]})
        self.assertIn('<GBRRI toSectionID="0" versionDesc="ZJDE0001" reportName="R55DEMO2" tmplName="R55DEMO2" '
                      'flags="1">', x)
        x, _ = compile1("Call Report(R55DEMO3, ZJDE0001)", call_targets={"R55DEMO3": []})
        self.assertIn('tmplName="No DS Name"', x)
        with self.assertRaises(BuildError):
            compile1("Call Report(R55NONE, ZJDE0001)")

    def test_selection_functions(self):
        x, _ = compile1('Set User Selection(BC F0006.CO, >=, "00001", Or)')
        self.assertIn('eFuncType="42"', x)
        self.assertIn("Set User Selection(BC Company (F0006), &lt;Greater Than or Equal To&gt;", x)
        self.assertIn("<LiteralInt>1</LiteralInt>", x)
        x, _ = compile1("Set User Sequence(BC F0006.MCU, Descending)")
        self.assertIn('eFuncType="39"', x)
        x, _ = compile1("Set Selection Append Flag(No)")
        self.assertIn('eFuncType="44"', x)
        self.assertIn("<LiteralString>2</LiteralString>", x)
        x, _ = compile1("Clear User Sequence")
        self.assertIn('summary_text="Clear User Sequence "', x)

    def test_section_functions(self):
        self.assertIn('eFuncType="32" summary_text="Hide Object(RC MCU)"', compile1("Hide RC MCU")[0])
        self.assertIn('summary_text="Show Object(RV NAME, )"', compile1("Show RV NAME")[0])
        self.assertIn('eFuncType="27"', compile1("Suppress Section Write")[0])
        self.assertIn('<DSOBJReportSection idSection="9"/>', compile1("Do Custom Section(RS Detail Row)")[0])
        with self.assertRaises(BuildError):
            compile1("Do Custom Section(RS Nope)")

    def test_catalog_sysfunc(self):
        x, _ = compile1("Stop Batch Processing")
        self.assertIn("<DSOBJUndefined/>", x)
        self.assertIn('eFuncType="', x)
        with self.assertRaises(BuildError) as e:
            compile1("Stop Batch Procesing")
        self.assertIn("Stop Batch Processing", str(e.exception))
        with self.assertRaises(BuildError):
            compile1("Disable Control(FC x)")       # an application function in a report

    def test_media_object(self):
        x, _ = compile1("Media Object Structures(GT55DEMO1, <Exist>, VA rpt_szName_NAME, BC F0006.MCU)")
        self.assertIn('eFuncType="30000"', x)
        self.assertIn("<LiteralString>GT55DEMO1</LiteralString>", x)

    def test_unparsable(self):
        with self.assertRaises(BuildError):
            compile1("this is not event rules")
        self.assertEqual(er.compile_lines(["", "  "], ctx()), [])

    def test_variable_xml_defaults_from_dd(self):
        name, x, typ = er.variable_xml(3, {"name": "evt_mnX_MATH01", "dd": "MATH01"}, 32, "evt_", "t", fixture_specs())
        self.assertEqual((name, typ), ("evt_mnX_MATH01", "MathNumeric"))
        self.assertIn('size="15"', x)
        with self.assertRaises(BuildError):
            er.variable_xml(1, {"name": "x", "dd": "MATH01"}, 32, "evt_", "t", fixture_specs())

    def test_grid_lint(self):
        w = er.grid_lint(['VA frm_row = "0"', "Get Grid Row(FC Grid, VA frm_row)", "VA x = GB UPMJ"])
        self.assertEqual(len(w), 2)
        self.assertEqual(er.grid_lint(["Get Grid Row(FC Grid, VA r)", "Copy Grid Row To Grid Buffer(FC Grid, VA r)",
                                       "VA x = GB UPMJ"]), [])


if __name__ == "__main__":
    unittest.main()
