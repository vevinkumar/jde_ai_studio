import unittest

from tests.helpers import reader
from jde_runner.query import QueryError


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.r = reader()

    def test_columns(self):
        res = self.r.table_columns("f0010")
        self.assertEqual([c["alias"] for c in res["columns"]], ["CO", "NAME", "CRCD"])
        with self.assertRaises(QueryError):
            self.r.table_columns("V0006A")

    def test_all_rows_and_columns(self):
        res = self.r.run("F0010")
        self.assertEqual(res["columns"], ["CO", "NAME", "CRCD"])
        self.assertEqual(len(res["rows"]), 3)

    def test_equality_keeps_padding(self):
        res = self.r.run("F0006", ["MCU=          20"], ["DL01"])
        self.assertEqual(res["rows"], [["Warehouse North"]])
        self.assertEqual(self.r.run("F0006", ["MCU=20"], ["DL01"])["rows"], [])

    def test_in_and_not_in(self):
        res = self.r.run("F0010", ["CO IN 00001|00100"], ["CO"])
        self.assertEqual(sorted(r[0] for r in res["rows"]), ["00001", "00100"])
        res = self.r.run("F0010", ["CO NOT IN 00001|00100"], ["CO"])
        self.assertEqual(res["rows"], [["00002"]])

    def test_numeric_and_date_ranges(self):
        res = self.r.run("F0006", ["AN8 BETWEEN 1002|1003"], ["AN8"])
        self.assertEqual([r[0] for r in res["rows"]], ["1002", "1003"])
        res = self.r.run("F0006", ["AN8 NOT BETWEEN 1002|1003"], ["AN8"])
        self.assertEqual([r[0] for r in res["rows"]], ["1001", "2001"])
        res = self.r.run("F0006", ["UPMJ>=03/01/2026", "UPMJ<2026-07-01"], ["DL01", "UPMJ"])
        self.assertEqual(res["rows"], [["Warehouse North", "2026-03-02"], ["Warehouse South", "2026-06-30"]])

    def test_bad_values(self):
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["UPMJ=31/31/2026"])
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["AN8=abc"])
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["AN8 BETWEEN 1"])
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["NOPE=1"])
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["AN8 LIKE 1%"])
        with self.assertRaises(QueryError):
            self.r.run("F0006; DROP", [])

    def test_like_and_or_groups(self):
        res = self.r.run("F0006", ["DL01 LIKE Warehouse%"], ["DL01"])
        self.assertEqual(len(res["rows"]), 2)
        res = self.r.run("F0006", ["DL01 LIKE %North", "OR", "CO=00001"], ["MCU"])
        self.assertEqual(sorted(r[0] for r in res["rows"]), ["          10", "          20"])
        res = self.r.run("F0006", ["STYL=BS", "OR", "CO=00002"], ["DL01"])
        self.assertEqual(sorted(r[0] for r in res["rows"]), ["Europe Office", "Head Office", "Warehouse South"])
        with self.assertRaises(QueryError):
            self.r.run("F0006", ["OR", "CO=00001"])

    def test_text_columns_filter_after_fetch(self):
        res = self.r.run("F00165", ["GDTXKY LIKE 2%"], ["GDTXKY"])
        self.assertEqual(res["rows"], [["20|second note"]])
        res = self.r.run("F00165", ["GDTXKY=10|note one"], ["GDOBNM"])
        self.assertEqual(res["rows"], [["GT0006"]])  # '|' splits only IN lists; '=' keeps the whole value
        res = self.r.run("F00165", ["GDTXKY IN 10|note one"], ["GDOBNM"])
        self.assertEqual(res["rows"], [])

    def test_count_and_limits(self):
        self.assertEqual(self.r.run("F0006", ["CO=00001"], count=True)["count"], 2)
        res = self.r.run("F0006", [], ["MCU"], max_rows=2)
        self.assertEqual(len(res["rows"]), 2)
        self.assertTrue(res["truncated"])
        capped = reader(row_cap=1).run("F0010", [], ["CO"], max_rows=50)
        self.assertEqual(capped["limit"], 1)

    def test_business_view(self):
        res = self.r.run("V0006A", ["F0006.CO=00002"], ["F0006.MCU", "F0010.NAME"])
        self.assertEqual(res["columns"], ["F0006.MCU", "F0010.NAME"])
        self.assertEqual(res["rows"], [["          30", "Demo Services"]])
        with self.assertRaises(QueryError):
            self.r.run("V0006A", [], ["MCU"])
        with self.assertRaises(QueryError):
            self.r.run("V0006A")
        self.assertEqual(self.r.run("V0006A", [], count=True)["count"], 2)

    def test_datasource(self):
        res = self.r.run("F0010", [], ["CO"], datasource="Business Data - TEST")
        self.assertEqual(res["datasource"], "Business Data - TEST")
        from jde_runner.kernel import KernelError
        with self.assertRaises(KernelError):
            self.r.run("F0010", [], ["CO"], datasource="Nowhere")


if __name__ == "__main__":
    unittest.main()


class TolerantFilterTests(unittest.TestCase):
    def setUp(self):
        self.r = reader()

    def test_sql_style(self):
        res = self.r.run("F0006", ["CO = '00001' AND STYL = 'IS'"], ["DL01"])
        self.assertEqual(res["rows"], [["Warehouse North"]])
        res = self.r.run("F0006", ["STYL IN ('BS', 'IS')", "CO = 00002"], ["DL01"])
        self.assertEqual(res["rows"], [["Warehouse South"]])
        res = self.r.run("F0006", ["AN8 BETWEEN 1002 AND 1003"], ["AN8"])
        self.assertEqual([r[0] for r in res["rows"]], ["1002", "1003"])
        res = self.r.run("F0006", ["STYL = 'BS' OR CO = '00002'"], ["DL01"])
        self.assertEqual(len(res["rows"]), 3)

    def test_padding_still_kept(self):
        res = self.r.run("F0006", ["MCU=          20"], ["DL01"])
        self.assertEqual(res["rows"], [["Warehouse North"]])
        res = self.r.run("F0006", ["MCU = '          20'"], ["DL01"])
        self.assertEqual(res["rows"], [["Warehouse North"]])

    def test_unknown_column_lists_aliases(self):
        with self.assertRaisesRegex(QueryError, "aliases are: MCU, DL01"):
            self.r.run("F0006", [], ["BU"])
