import unittest

from tests.helpers import reader
from jde_runner.meta import Meta


class MetaTests(unittest.TestCase):
    def setUp(self):
        self.m = Meta(reader())

    def test_dd_item(self):
        d = self.m.dd_item("STYL")
        self.assertTrue(d["found"])
        self.assertEqual(d["data_type"], "String")
        self.assertEqual(d["udc"], "00/MC")
        self.assertEqual(d["texts"][0]["DSCA"], "Business Unit Type")
        self.assertIn("glossary", self.m.dd_item("MCU"))
        self.assertFalse(self.m.dd_item("NOPE")["found"])

    def test_udc(self):
        u = self.m.udc("00", "MC")
        self.assertEqual(u["header"]["DL01"], "Business Unit Type")
        self.assertEqual([v["KY"] for v in u["values"]], ["BS", "IS"])
        self.assertEqual(self.m.udc("00", "MC", ["IS"])["count"], 1)

    def test_object_and_project(self):
        o = self.m.object("R0006P", versions=True)
        self.assertEqual(o["librarian"]["FUNO"], "UBE")
        self.assertEqual(len(o["status"]), 2)
        self.assertEqual(o["versions"][0]["VERS"], "XJDE0001")
        self.assertIsNone(self.m.object("NOPE")["librarian"])
        p = self.m.project("PRJ100_01")
        self.assertEqual(p["count"], 1)
        self.assertEqual(p["objects"][0]["OMWOBJID"], "R0006P")

    def test_where_used(self):
        w = self.m.where_used("F0006")
        self.assertEqual([i["object"] for i in w["items"]], ["P0006", "R0006P"])
        u = self.m.where_used("R0006P", uses=True)
        self.assertEqual(u["components"], {"TBLE": ["F0006"]})
        self.assertEqual(u["references"], [{"object": "F0010", "how": "TBLIO", "where": ["S1"]}])
        d = self.m.where_used("MCU", "data_item")
        self.assertEqual(d["items"][0]["where"], ["Section Business Units"])
        f = self.m.where_used("GetBusinessUnitInfo", "function")
        self.assertEqual(f["items"][0]["object"], "P0006")
        self.assertEqual(f["defined_in"][0]["OBNM"], "B0000001")
        with self.assertRaises(ValueError):
            self.m.where_used("X", "other")


if __name__ == "__main__":
    unittest.main()


class FindTests(unittest.TestCase):
    def test_find_tables(self):
        m = Meta(reader())
        res = m.find_objects("business unit master")
        self.assertEqual([i["object"] for i in res["items"]], ["F0006", "F550006"])
        self.assertEqual(m.find_objects("company", "TBLE")["items"][0]["object"], "F0010")
        self.assertEqual(m.find_objects("business unit", "APPL")["items"][0]["object"], "P0006")
        with self.assertRaises(ValueError):
            m.find_objects("x", "MENU")
