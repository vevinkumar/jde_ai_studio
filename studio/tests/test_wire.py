import time
import unittest

from tests.helpers import ROOT
from jde_studio import wire


class WireTests(unittest.TestCase):
    def setUp(self):
        self.secret = wire.new_secret()
        self.nonces = wire.NonceCache()

    def test_copies_are_identical(self):
        a = (ROOT / "studio" / "src" / "jde_studio" / "wire.py").read_bytes()
        b = (ROOT / "runner" / "src" / "jde_runner" / "link" / "wire.py").read_bytes()
        self.assertEqual(a, b, "keep the two wire.py files identical")

    def test_valid_command(self):
        m = wire.make_command(self.secret, "rnr_1", "jde_query", {"table": "F0010"})
        cmd = wire.check_command(self.secret, "rnr_1", m, self.nonces)
        self.assertEqual(cmd["tool"], "jde_query")

    def test_refusals(self):
        m = wire.make_command(self.secret, "rnr_1", "jde_query", {"table": "F0010"})
        wire.check_command(self.secret, "rnr_1", m, self.nonces)
        with self.assertRaisesRegex(wire.WireError, "replayed"):
            wire.check_command(self.secret, "rnr_1", m, self.nonces)
        with self.assertRaisesRegex(wire.WireError, "another runner"):
            wire.check_command(self.secret, "rnr_2", wire.make_command(self.secret, "rnr_1", "t", {}), self.nonces)
        with self.assertRaisesRegex(wire.WireError, "signature"):
            wire.check_command(wire.new_secret(), "rnr_1", wire.make_command(self.secret, "rnr_1", "t", {}),
                               self.nonces)
        tampered = wire.make_command(self.secret, "rnr_1", "jde_query", {"table": "F0010"})
        tampered["cmd"]["args"]["table"] = "F0101"
        with self.assertRaisesRegex(wire.WireError, "signature"):
            wire.check_command(self.secret, "rnr_1", tampered, self.nonces)
        old = wire.make_command(self.secret, "rnr_1", "t", {}, ttl=-1)
        with self.assertRaisesRegex(wire.WireError, "expired"):
            wire.check_command(self.secret, "rnr_1", old, self.nonces)

    def test_signed_messages(self):
        m = wire.make_signed(self.secret, "result", {"id": "x", "result": {"isError": False}})
        self.assertEqual(wire.check_signed(self.secret, m)["id"], "x")
        m["body"]["id"] = "y"
        with self.assertRaises(wire.WireError):
            wire.check_signed(self.secret, m)
        m2 = wire.make_signed(self.secret, "result", {"id": "x"})
        m2["type"] = "welcome"
        with self.assertRaises(wire.WireError):
            wire.check_signed(self.secret, m2)

    def test_mask_roundtrip(self):
        key = b"\x01\x02\x03\x04"
        data = bytes(range(256)) * 3
        self.assertEqual(wire._xor(wire._xor(data, key), key), data)
        self.assertEqual(wire._xor(b"", key), b"")


if __name__ == "__main__":
    unittest.main()
