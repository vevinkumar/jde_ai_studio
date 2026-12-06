"""Test row writes on the fake table store."""
import unittest

from tests.test_omw_fakes import make_ctx, run

from jde_runner.context import OpError
from jde_runner.features.rows import key_values


class KeyTests(unittest.TestCase):
    def test_key_values(self):
        cols = ["doco", "lnid", "itm"]
        self.assertEqual(key_values(cols, {"LNID": 1, "doco": "100"}), ["100", 1])
        self.assertEqual(key_values(cols, ["100"]), ["100"])
        for key, msg in [({"LNID": 1}, "leading key columns"), ({"MCU": "x"}, "not a key column"),
                         (["1", "2", "3", "4"], "3 key columns"), ("100", "ALIAS")]:
            with self.assertRaises(OpError, msg=str(key)) as cm:
                key_values(cols, key)
            self.assertIn(msg, str(cm.exception))


class RowsTests(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(self)
        self.t = self.ctx.omw_session.tables

    def test_insert(self):
        res = run(self.ctx, "jde_rows_write", table="f55demo1", op="insert",
                  values={"MCU": "       DEMO2", "DL01": "Second", "AMT": "2.5", "DTE": "2026-02-03"})
        self.assertEqual(res["rows"][0]["DL01"], "Second")
        self.assertEqual(res["environment"], "DEMO920")
        with self.assertRaisesRegex(OpError, "already has a row"):
            run(self.ctx, "jde_rows_write", table="F55DEMO1", op="insert", values={"MCU": "       DEMO2"})
        with self.assertRaisesRegex(OpError, "key columns MCU are required"):
            run(self.ctx, "jde_rows_write", table="F55DEMO1", op="insert", values={"DL01": "x"})
        with self.assertRaisesRegex(OpError, "NOPE is not a column"):
            run(self.ctx, "jde_rows_write", table="F55DEMO1", op="insert", values={"MCU": "x", "NOPE": 1})

    def test_update(self):
        res = run(self.ctx, "jde_rows_write", table="F55DEMO2", op="update", key={"DOCO": 100, "LNID": 2},
                  values={"DSC1": "Changed"})
        self.assertEqual(res["rows"][0]["DSC1"], "Changed")
        with self.assertRaisesRegex(OpError, "full key"):
            run(self.ctx, "jde_rows_write", table="F55DEMO2", op="update", key={"DOCO": 100}, values={"DSC1": "x"})
        with self.assertRaisesRegex(OpError, "cannot be updated"):
            run(self.ctx, "jde_rows_write", table="F55DEMO2", op="update", key={"DOCO": 100, "LNID": 2},
                values={"LNID": 3})
        with self.assertRaisesRegex(OpError, "no F55DEMO2 row"):
            run(self.ctx, "jde_rows_write", table="F55DEMO2", op="update", key={"DOCO": 999, "LNID": 1},
                values={"DSC1": "x"})

    def test_delete_partial_key(self):
        res = run(self.ctx, "jde_rows_write", table="F55DEMO2", op="delete", key={"DOCO": 100})
        self.assertEqual(res["count"], 2)
        self.assertEqual([r["dsc1"] for r in self.t.select("F55DEMO2", [])], ["Other"])
        with self.assertRaisesRegex(OpError, "needs key"):
            run(self.ctx, "jde_rows_write", table="F55DEMO2", op="delete")

    def test_only_custom_tables_in_write_environments(self):
        with self.assertRaisesRegex(OpError, "custom tables"):
            run(self.ctx, "jde_rows_write", table="F0101", op="delete", key={"AN8": 1})
        ctx = make_ctx(self, policy={"write_environments": ["OTHER920"]})
        with self.assertRaisesRegex(OpError, "not allowed in environment"):
            run(ctx, "jde_rows_write", table="F55DEMO1", op="insert", values={"MCU": "x"})
        ctx = make_ctx(self, policy={"refused_actions": ["rows"]})
        with self.assertRaisesRegex(OpError, "refuses 'rows'"):
            run(ctx, "jde_rows_write", table="F55DEMO1", op="insert", values={"MCU": "x"})


if __name__ == "__main__":
    unittest.main()
