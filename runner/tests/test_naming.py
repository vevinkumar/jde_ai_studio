import unittest

from tests.helpers import ROOT  # noqa: F401

from jde_runner import naming


class NamingTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(naming.parse("prj100_01"), {"base": "PRJ100", "seq": "01", "kind": ""})
        self.assertEqual(naming.parse("PRJ100_01U")["kind"], "U")
        self.assertEqual(naming.parse("MY_BASE_02N"), {"base": "MY_BASE", "seq": "02", "kind": "N"})
        for bad in ("PRJ100", "PRJ100_1", "PRJ100_01X", "_01", "PRJ100_001", "A" * 28 + "_01", ""):
            self.assertIsNone(naming.parse(bad), bad)

    def test_projects_and_plan(self):
        self.assertEqual(naming.projects("PRJ100"), {"build": "PRJ100_01", "N": "PRJ100_01N", "V": "PRJ100_01V",
                                                     "U": "PRJ100_01U"})
        p = naming.plan("PRJ100", 2, ["APPL", "APPLVER", "ORCH", "SE_TASK", "WHATEVER"])
        self.assertEqual(p["objects"], {"APPL": "PRJ100_02", "APPLVER": "PRJ100_02N", "ORCH": "PRJ100_02U",
                                        "SE_TASK": "PRJ100_02V", "WHATEVER": None})
        with self.assertRaises(ValueError):
            naming.project_name("bad base!", 1, "")

    def test_check(self):
        self.assertEqual(naming.check("PRJ100_01", "UBE"), (True, ""))
        ok, msg = naming.check("PRJ100_01N", "UBEVER")
        self.assertFalse(ok)
        self.assertIn("PRJ100_01 ", msg + " ")
        ok, msg = naming.check("PRJ100_01", "APPLVER")
        self.assertFalse(ok)
        self.assertIn("PRJ100_01N", msg)
        self.assertEqual(naming.check("PRJ100_01U", "ORCH"), (True, ""))
        ok, msg = naming.check("PRJ100_01V", "NEWTYPE")
        self.assertTrue(ok)
        self.assertIn("not covered", msg)
        ok, msg = naming.check("LEGACY1", "UBE")
        self.assertFalse(ok)
        self.assertIn("naming convention", msg)

    def test_next_projects(self):
        nxt = naming.next_projects("PRJ100", ["PRJ100_01", "PRJ100_01N", "PRJ100_03U", "PRJ1000", "OTHER_07"])
        self.assertEqual(nxt["sequence"], "04")
        self.assertEqual(nxt["projects"]["U"], "PRJ100_04U")
        self.assertEqual(naming.next_projects("NEW1", [])["projects"]["build"], "NEW1_01")
        with self.assertRaises(ValueError):
            naming.next_projects("PRJ100", ["PRJ100_99"])

    def test_every_type_has_one_kind(self):
        seen = [t for ts in naming.TYPES.values() for t in ts]
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(naming.kind_of("orch"), "U")


if __name__ == "__main__":
    unittest.main()
