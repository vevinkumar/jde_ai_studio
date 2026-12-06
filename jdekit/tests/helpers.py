from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "jdekit" / "src",):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture_specs():
    """FixtureSpecs with the layouts of tests/fixtures/jdekit_specs.json (standard tables, views, data structures
    and data dictionary items used by the generator tests)."""
    import json
    from jdekit.specs import FixtureSpecs
    return FixtureSpecs(json.loads((FIXTURES / "jdekit_specs.json").read_text(encoding="utf-8")))


TABLE_DEF = {"name": "F55DEMO1", "description": "Demo Status", "prefix": "DM",
             "columns": [{"dd": "MCU"}, {"dd": "DL01"}, {"dd": "AMT"}, {"dd": "USER"}, {"dd": "JOBN"},
                         {"dd": "UPMJ"}, {"dd": "UPMT"}],
             "indexes": [{"name": "PrimaryKey", "primary": True, "unique": True, "keys": ["MCU"]},
                         {"name": "ByDate", "keys": ["UPMJ D", "MCU"]}]}
DS_DEF = {"name": "D55DEMO1", "type": "BSFN", "description": "Get Demo Status",
          "items": [{"dd": "MCU", "io": "IN", "required": True}, {"dd": "DL01", "io": "OUT"},
                    {"dd": "EV01", "field": "cErrorFlag", "io": "OUT"}]}
REPORT_DEF = {
    "name": "R55DEMO1", "description": "Demo Business Units", "po_template": "T55DEMO9",
    "variables": [{"name": "rpt_mnRows_MATH01", "dd": "MATH01"}, {"name": "rpt_szName_NAME", "dd": "NAME"},
                  {"name": "rpt_cValid_EV01", "dd": "EV01"}],
    "interconnect": [{"field": "szCompany_CO", "dd": "CO", "size": 5}],
    "sections": [{
        "title": "Business Units", "view": "V0006A",
        "columns": [{"table": "F0006", "dd": "CO"}, {"table": "F0006", "dd": "MCU"}, {"table": "F0006", "dd": "DL01"},
                    {"dd": "NAME", "datatype": "String", "length": 30}],
        "sort": [["F0006", "CO", "break"], ["F0006", "MCU"]],
        "data_selection": 'BC F0006.CO = "00001" Or BC F0006.CO = PO szCompany_CO',
        "events": {
            "initialize": ["Set Selection Append Flag(Yes)",
                           "Set User Selection(BC F0006.CO, =, RI szCompany_CO, And)"],
            "do_section": [
                "// company name and business unit type check",
                "F0010.FetchSingle(1) BC F0006.CO = CO, VA rpt_szName_NAME <- NAME",
                "If SV File_IO_Status = CO ERROR", 'RV NAME = "*** no company ***"', "Else",
                "RV NAME = VA rpt_szName_NAME", "End If",
                'F0004ValidateUDCValue(D0000204) "00" -> SY, "MC" -> RT, BC F0006.STYL -> KY, '
                "VA rpt_cValid_EV01 <- EV01",
                "VA rpt_mnRows_MATH01 = VA rpt_mnRows_MATH01 + 1", "Hide RC MCU"]},
        "level_breaks": [{"on": "CO", "footer": {"title": "Company Total", "objects": [
            {"text": "Rows:", "dd": "MATH01"}, {"total": "MCU", "type": "CNT"}]}}]}],
    "report_footer": {"title": "Totals", "objects": [
        {"text": "All rows:", "dd": "MATH01"}, {"rv": "Rows", "dd": "MATH01", "datatype": "MathNumeric", "length": 15}],
        "events": {"do_section": ["RV MATH01 = VA rpt_mnRows_MATH01",
                                  "Call Report(R55DEMO2, ZJDE0001) RI szCompany_CO -> szCo_CO"]}},
    "call_targets": {"R55DEMO2": [{"field": "szCo_CO", "dd": "CO", "size": 5}]}}
