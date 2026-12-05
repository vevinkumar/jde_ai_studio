import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEMO_PROFILE, SRC


class McpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        profile = json.loads(DEMO_PROFILE.read_text())
        profile["fake_fixture"] = str((DEMO_PROFILE.parent / profile["fake_fixture"]).resolve())
        profile["runner"]["work_dir"] = str(tmp / "work")
        (tmp / "p.json").write_text(json.dumps(profile))
        (tmp / "q.json").write_text(json.dumps({"mode": "read", "allowed_datasources": ["Business Data - *"]}))
        cls.work = tmp / "work"
        env = dict(os.environ, PYTHONPATH=str(SRC))
        cls.proc = subprocess.Popen([sys.executable, "-m", "jde_runner", "serve", "--profile", str(tmp / "p.json"),
                                     "--policy", str(tmp / "q.json")], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, text=True, env=env)
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        cls.proc.stdin.close()
        cls.proc.wait(10)
        cls.proc.stdout.close()

    def rpc(self, method, params=None):
        type(self).n += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                          "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        self.assertEqual(reply["id"], self.n)
        return reply

    def tool(self, name, **args):
        res = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        text = res["content"][0]["text"]
        return res["isError"], text

    def test_handshake_and_list(self):
        r = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "jde-runner")
        names = {t["name"] for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertIn("jde_query", names)
        self.assertNotIn("op", self.rpc("tools/list")["result"]["tools"][0])
        self.assertIn("error", self.rpc("nope"))

    def test_query(self):
        err, text = self.tool("jde_query", table="F0010", where=["CRCD=USD"], cols=["CO", "NAME"])
        self.assertFalse(err, text)
        self.assertEqual(json.loads(text)["rows"], [["00001", "Demo Company"], ["00002", "Demo Services"]])

    def test_metadata_tools(self):
        err, text = self.tool("jde_udc", system_code="00", record_type="MC")
        self.assertFalse(err, text)
        self.assertEqual(json.loads(text)["count"], 2)
        err, text = self.tool("jde_probe")
        self.assertFalse(err, text)
        self.assertTrue(json.loads(text)["ok"])

    def test_refusals(self):
        err, text = self.tool("jde_query", table="F0010", datasource="Central Objects - PD920")
        self.assertTrue(err)
        self.assertIn("not allowed", text)
        err, text = self.tool("jde_query", table="F0010", bogus=1)
        self.assertTrue(err)
        err, text = self.tool("jde_project", project="X;DROP")
        self.assertTrue(err)
        err, text = self.tool("jde_query", table="F9999")
        self.assertTrue(err)
        self.assertIn("F9999", text)
        audit = (self.work / "audit.jsonl").read_text().splitlines()
        self.assertTrue(any(json.loads(line)["event"] == "refused" for line in audit))

    def test_job_polling(self):
        err, text = self.tool("jde_count", table="F0006", wait_seconds=0)
        view = json.loads(text)
        if "job_id" in view:
            err, text = self.tool("jde_job_status", job_id=view["job_id"], wait_seconds=30)
        self.assertFalse(err, text)
        self.assertEqual(json.loads(text)["count"], 4)

    def test_settings(self):
        err, text = self.tool("jde_settings")
        s = json.loads(text)
        self.assertEqual(s["policy"]["mode"], "read")
        self.assertEqual(s["profile"]["backend"], "fake")


if __name__ == "__main__":
    unittest.main()
