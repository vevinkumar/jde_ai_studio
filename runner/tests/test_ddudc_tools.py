"""Data dictionary items and UDC types on the fake session."""
import json
import unittest
from pathlib import Path

from tests.test_omw_fakes import make_ctx, run

from jde_runner.context import OpError
from jde_runner.features.ddudc import edit_rule

DD = {"alias": "Y55DEMO1", "type": "String", "size": 2, "member": "DemoStatusCode", "alpha": "Demo Status Code",
      "row": "Demo status code of the record", "column": ["Demo", "Status"], "upper": True, "allow_blank": True,
      "udc": "55|DM"}
UDC = {"system_code": "55", "type": "NW", "description": "Demo New Codes", "code_length": 2,
       "values": [{"code": "A", "description": "Active"}, {"code": "C", "description": "Closed", "special": "X",
                                                           "hard_coded": True}]}


class EditRuleTests(unittest.TestCase):
    def test_value_lists(self):
        vr = {"ower": "VALUE", "oer1": "Y N"}
        for d, typ, size, want in [
                ({"edit_rule": {"rule": "VALUE", "values": "YN"}}, "Char", 1, vr),
                ({"edit_rule": {"rule": "value", "values": "Y N"}}, "Char", 1, vr),
                ({"edit_rule": {"rule": "VALUE", "values": ["Y", "N"]}}, "Char", 1, vr),
                ({"edit_rule": {"rule": "VALUE", "values": "AB CD"}}, "String", 2, {"ower": "VALUE", "oer1": "AB CD"}),
                ({"edit_rule": {"rule": "VALUE", "values": "1 2 3"}}, "Numeric", 1, {"ower": "VALUE", "oer1": "1 2 3"}),
                ({}, "String", 2, {})]:
            self.assertEqual(edit_rule(d, typ, size), want)
        udc = edit_rule({"udc": "h00|yn"}, "Char", 1)
        self.assertEqual((udc["ower"], udc["oer1"], udc["oer2"], udc["cntt"]), ("UDC", "H00", "YN", "1"))

    def test_refused(self):
        for d, typ, size in [({"edit_rule": {"rule": "VALUE", "values": "YES NO"}}, "Char", 1),
                             ({"edit_rule": {"rule": "VALUE", "values": "YY"}}, "Char", 1),
                             ({"upper": True, "edit_rule": {"rule": "VALUE", "values": "yn"}}, "Char", 1),
                             ({"edit_rule": {"rule": "RANGE", "values": "1 9"}}, "Numeric", 1),
                             ({"edit_rule": {"rule": "VALUE", "values": "A B"}}, "Numeric", 1),
                             ({"edit_rule": {"rule": "VALUE", "values": "1"}}, "Date", 6),
                             ({"udc": "H00|YN", "edit_rule": {"rule": "VALUE", "values": "YN"}}, "Char", 1),
                             ({"udc": "bad"}, "Char", 1)]:
            with self.assertRaises(OpError, msg=str(d)):
                edit_rule(d, typ, size)


class DdTests(unittest.TestCase):
    def test_create(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        res = run(ctx, "jde_dd_create", project="PRJ100_01", definition=DD)
        self.assertTrue(res["added_to_project"])
        rows = {op[1]: op[2] for op in s.tables.log if op[0] == "insert"}
        self.assertEqual(sorted(rows), ["F9200", "F9202", "F9203", "F9210"])
        f9210 = rows["F9210"]
        self.assertEqual((f9210["dtat"], f9210["owtp"], f9210["dtas"], f9210["owdi"]), ("A", "2", 2, "DemoStatusCode"))
        self.assertEqual((f9210["ower"], f9210["oer1"], f9210["oer2"], f9210["cntt"], f9210["sfmn"]),
                         ("UDC", "55", "DM", "1", "W0005SB"))
        self.assertEqual((f9210["uper"], f9210["albk"], f9210["pid"], f9210["user"]), ("Y", "Y", "P92001", "DEMO"))
        self.assertEqual(rows["F9203"]["dscc"], "DEMOSTATUSCODE")
        self.assertEqual(rows["F9202"]["ch1"], "Demo")
        self.assertEqual(s.calls[-1], ("ptiOMWAddObjectToProject", ("PRJ100_01", "Y55DEMO1", "DD", "E920")))
        date = run(make_ctx(self), "jde_dd_create", project="PRJ100_01",
                   definition={"alias": "Y55DEMO2", "type": "Date", "member": "DemoReviewDate",
                               "alpha": "Demo Review Date"})
        self.assertEqual(date["size"], 6)

    def test_replace(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        with self.assertRaisesRegex(OpError, "already exists"):
            run(ctx, "jde_dd_create", project="PRJ100_01", definition=dict(DD, alias="Y55DEMO9"))
        res = run(ctx, "jde_dd_create", project="PRJ100_01", definition=dict(DD, alias="Y55DEMO9", replace=True))
        self.assertFalse(res["added_to_project"])
        self.assertEqual(res["replaced"], {"F9200": 1, "F9202": 1, "F9203": 1, "F9210": 1})
        old = json.loads(Path(res["backup"]).read_text())
        self.assertEqual(old["F9203"][0]["dsca"], "Old alpha")
        self.assertIn(("purge_dd_cache", ("Y55DEMO9",)), s.calls)
        self.assertEqual(len(s.tables.select("F9210", ["Y55DEMO9"])), 1)
        with self.assertRaisesRegex(OpError, "not an object of project PRJ100_01: not replaced"):
            run(ctx, "jde_dd_create", project="PRJ100_01",
                definition=dict(DD, alias="Y55DEMO8", member="DemoOther", replace=True))

    def test_refusals(self):
        ctx = make_ctx(self)
        for d, msg in [(dict(DD, member="DemoUsedMember"), "already used by Y55DEMO8"),
                       (dict(DD, alias="Y54DEMO1"), "not a custom"),
                       (dict(DD, alias="Y55OTHER"), "not in the confirmed scope"),
                       (dict(DD, alias="TOO-LONG-ALIAS"), "alias"),
                       (dict(DD, type="Blob"), "type must be one of"),
                       (dict(DD, size=None), "size is required"),
                       (dict(DD, column=["x" * 21]), "column"),
                       (dict(DD, member="1bad"), "member"),
                       (dict(DD, decimals=1), "decimals"),
                       (dict(DD, system_code="54"), "not a custom system code")]:
            with self.assertRaises(OpError, msg=str(d)) as cm:
                run(ctx, "jde_dd_create", project="PRJ100_01", definition=d)
            self.assertIn(msg, str(cm.exception))
        with self.assertRaisesRegex(OpError, "belong in PRJ100_01 "):
            run(ctx, "jde_dd_create", project="PRJ100_01N", definition=DD)
        self.assertEqual(ctx.omw_session.tables.log, [])


class UdcTests(unittest.TestCase):
    def test_create(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        res = run(ctx, "jde_udc_create", project="PRJ100_01N", definition=UDC)
        self.assertEqual(res["udc"], "55|NW")
        inserts = [op for op in s.tables.log if op[0] == "insert"]
        self.assertEqual([op[1] for op in inserts], ["F0004", "F0005", "F0005"])
        self.assertEqual(inserts[0][2]["cdl"], 2)
        self.assertEqual(inserts[1][2]["ky"], "         A")
        self.assertEqual((inserts[2][2]["sphd"], inserts[2][2]["hrdc"], inserts[2][2]["pid"]), ("X", "Y", "EP0004A"))
        self.assertEqual(s.calls[-1], ("ptiOMWAddObjectToProject", ("PRJ100_01N", "55|NW", "UDC", "E920")))

    def test_replace(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_udc_create", project="PRJ100_01N", definition=dict(UDC, type="DM", replace=True))
        self.assertEqual(res["replaced"], {"F0004": 1, "F0005": 1})
        self.assertFalse(res["added_to_project"])
        self.assertEqual(len(ctx.omw_session.tables.select("F0005", ["55", "DM"])), 2)
        with self.assertRaisesRegex(OpError, "not an object of project"):
            run(ctx, "jde_udc_create", project="PRJ100_01N", definition=dict(UDC, type="XX", replace=True))
        with self.assertRaisesRegex(OpError, "already exists"):
            run(ctx, "jde_udc_create", project="PRJ100_01N", definition=dict(UDC, type="DM"))

    def test_refusals(self):
        ctx = make_ctx(self)
        for d, msg in [(dict(UDC, system_code="01"), "55-59"),
                       (dict(UDC, type="N"), "2 characters"),
                       (dict(UDC, type="QQ"), "not in the confirmed scope"),
                       (dict(UDC, code_length=1, values=[{"code": "AB", "description": "x"}]), "code_length"),
                       (dict(UDC, values=[{"code": "A", "description": "x"}, {"code": "A", "description": "y"}]),
                        "unique"),
                       (dict(UDC, numeric=True), "digits"),
                       (dict(UDC, values=[]), "values"),
                       (dict(UDC, description=""), "description")]:
            with self.assertRaises(OpError, msg=str(d)) as cm:
                run(ctx, "jde_udc_create", project="PRJ100_01N", definition=d)
            self.assertIn(msg, str(cm.exception))
        with self.assertRaisesRegex(OpError, "belong in PRJ100_01N"):
            run(ctx, "jde_udc_create", project="PRJ100_01", definition=UDC)


if __name__ == "__main__":
    unittest.main()
