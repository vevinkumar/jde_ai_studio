import unittest

from tests.helpers import ROOT  # noqa: F401
from jdekit import api
from jdekit.specs import FixtureSpecs, SpecError


class ApiTests(unittest.TestCase):
    def test_unknown_kind(self):
        with self.assertRaises(api.BuildError):
            api.build("nope", {}, FixtureSpecs({}))

    def test_fixture_specs(self):
        s = FixtureSpecs({"tables": {"F0010": {"name": "F0010", "columns": [], "indexes": {}}}})
        self.assertEqual(s.table("f0010")["name"], "F0010")
        with self.assertRaises(SpecError):
            s.view("V0010A")


if __name__ == "__main__":
    unittest.main()
