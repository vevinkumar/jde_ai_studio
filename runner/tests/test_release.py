import unittest

from tests.helpers import SRC  # noqa: F401  (puts the package on the path)
from jde_runner.kernel.winver import tools_release_from
from jde_runner.probe import release_matches


class ReleaseTests(unittest.TestCase):
    def test_generic_file_versions_are_ignored(self):
        self.assertIsNone(tools_release_from("1.0.0.1"))
        self.assertIsNone(tools_release_from(None))
        self.assertEqual(tools_release_from("9.2.26.1"), "9.2.26.1")

    def test_matching(self):
        self.assertTrue(release_matches("9.2.26.1", "9.2.26"))
        self.assertFalse(release_matches("9.2.8.0", "9.2.26"))
        self.assertFalse(release_matches("9.2.260", "9.2.26"))


if __name__ == "__main__":
    unittest.main()
