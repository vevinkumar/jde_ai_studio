import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEMO_PROFILE, EXAMPLE_POLICY, EXAMPLE_PROFILE
from jde_runner.config import ALWAYS_REFUSED, ConfigError, PolicyError, load_policy, load_profile


def write(d: dict) -> Path:
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(d, f)
    f.close()
    return Path(f.name)


class ProfileTests(unittest.TestCase):
    def test_examples_load(self):
        p = load_profile(EXAMPLE_PROFILE)
        self.assertEqual(p.backend, "jdb")
        self.assertEqual(p.tools_release, "9.2.26")
        d = load_profile(DEMO_PROFILE)
        self.assertTrue(d.fake_fixture.exists())

    def test_other_release_refused(self):
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.8", "backend": "fake", "fake_fixture": "a"}))
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.260", "backend": "fake", "fake_fixture": "a"}))
        p = load_profile(write({"name": "x", "tools_release": "9.2.26.1", "backend": "fake", "fake_fixture": "a"}))
        self.assertEqual(p.tools_release, "9.2.26.1")

    def test_backend_requirements(self):
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.26", "backend": "jdb"}))
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.26", "backend": "fake"}))
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.26", "backend": "other"}))

    def test_runner_limits(self):
        with self.assertRaises(ConfigError):
            load_profile(write({"name": "x", "tools_release": "9.2.26", "backend": "fake", "fake_fixture": "a",
                                "runner": {"wait_seconds": 0}}))


class PolicyTests(unittest.TestCase):
    def test_example(self):
        p = load_policy(EXAMPLE_POLICY)
        self.assertEqual(p.mode, "read")
        self.assertTrue(ALWAYS_REFUSED <= p.refused_actions)

    def test_datasource_patterns(self):
        p = load_policy(write({"allowed_datasources": ["Business Data - *"]}))
        self.assertTrue(p.datasource_allowed(None))
        self.assertTrue(p.datasource_allowed("business data - test"))
        self.assertFalse(p.datasource_allowed("Control Tables - Prod"))
        with self.assertRaises(PolicyError):
            p.check_datasource("Central Objects - PD920")
        self.assertFalse(load_policy(write({})).datasource_allowed("Business Data - TEST"))

    def test_always_refused_cannot_be_removed(self):
        p = load_policy(write({"refused_actions": []}))
        self.assertTrue(p.is_refused("checkin"))
        self.assertTrue(p.is_refused("load_project_from_par"))

    def test_custom_codes(self):
        with self.assertRaises(ConfigError):
            load_policy(write({"custom_system_codes": ["54"]}))
        with self.assertRaises(ConfigError):
            load_policy(write({"mode": "admin"}))


if __name__ == "__main__":
    unittest.main()
