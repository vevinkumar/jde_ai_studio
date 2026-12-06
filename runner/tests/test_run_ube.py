import base64
import datetime as dt
import hashlib
import json
import os
import time
import unittest

from tests.test_dev_support import DevCase

from jde_runner.context import OpError
from jde_runner.kernel import ube as ku


class LaunchTests(DevCase):
    def test_launch_returns_outputs_and_journal(self):
        (self.queue / "R55DEMO1_V55DEMO1_D261201_T080000000.pdf").write_bytes(b"old")
        res = self.run_tool("jde_ube_launch", report="r55demo1", version="v55demo1")
        self.assertEqual(res["status"], "done")
        self.assertEqual(res["return_code"], 1)
        self.assertEqual(res["where"], "LOCAL")
        self.assertEqual(res["title"], "Demo version one")
        self.assertEqual(res["job"], "R55DEMO1_V55DEMO1_D261205_T101112001")
        self.assertEqual([o["file"] for o in res["outputs"]],
                         ["R55DEMO1_V55DEMO1_D261205_T101112001.csv", "R55DEMO1_V55DEMO1_D261205_T101112001.pdf"])
        self.assertEqual(self.backend.ports["ube"].launches, [("R55DEMO1", "V55DEMO1", "DV920", "DEMOPC")])
        journal = [json.loads(x) for x in (self.ctx.work_dir / "ube_launches.jsonl").read_text().splitlines()]
        self.assertEqual([j["phase"] for j in journal], ["start", "end"])
        self.assertEqual(journal[1]["job"], res["job"])
        self.assertEqual(journal[0]["time_limit_seconds"], 600)

    def test_launch_failure_and_no_output(self):
        self.backend.ports["ube"].result = 0
        res = self.run_tool("jde_ube_launch", report="R55DEMO1", version="V55DEMO1")
        self.assertEqual((res["status"], res["job"], res["outputs"]), ("failed", None, []))
        self.assertIn("jde_logs", res["note"])
        self.backend.ports["ube"].result = 1
        self.backend.ports["ube"].queue = None
        res = self.run_tool("jde_ube_launch", report="R55DEMO1", version="V55DEMO1")
        self.assertEqual(res["status"], "done_without_output")

    def test_launch_checks(self):
        with self.assertRaisesRegex(OpError, "not found in F983051"):
            self.run_tool("jde_ube_launch", report="R55DEMO1", version="NOPE")
        with self.assertRaisesRegex(OpError, "not a report"):
            self.run_tool("jde_ube_launch", report="P55DEMO1", version="ZJDE0001")
        self.write_environments = ["PY920"]
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "not allowed in environment"):
            self.run_tool("jde_ube_launch", report="R55DEMO1", version="V55DEMO1")
        self.mode = "read"
        self.ctx = self.context()
        with self.assertRaisesRegex(OpError, "read-only"):
            self.run_tool("jde_ube_launch", report="R55DEMO1", version="V55DEMO1")
        self.assertEqual(self.backend.ports["ube"].launches, [])


class JobsTests(DevCase):
    def setUp(self):
        super().setUp()
        today = dt.date.today()
        self.backend._db["tables"]["F986110"]["rows"] = [
            {"JOBNBR": 101, "JOBSTS": "D", "FNDFUF2": "R55DEMO1_V55DEMO1_101_PDF", "USER": "DEMO",
             "EXEHOST": "BATCH01", "SBMDATE": today.isoformat()},
            {"JOBNBR": 102, "JOBSTS": "E", "FNDFUF2": "R55DEMO2_V55DEMO1_102_PDF", "USER": "DEMO",
             "EXEHOST": "BATCH01", "SBMDATE": today.isoformat()},
            {"JOBNBR": 50, "JOBSTS": "D", "FNDFUF2": "R55DEMO1_V55DEMO1_50_PDF", "USER": "DEMO",
             "EXEHOST": "BATCH01", "SBMDATE": (today - dt.timedelta(days=30)).isoformat()}]
        for name, age in (("R55DEMO1_V55DEMO1_D261204_T090000000.pdf", 100),
                          ("R55DEMO1_V55DEMO1_D261204_T090000000.log", 100),
                          ("R55DEMO1_V55DEMO2_D261205_T090000000.pdf", 10),
                          ("R55DEMO1_V55DEMO1_101_PDF.pdf", 50), ("notes.txt", 1), ("R55DEMO1.tmp", 1)):
            p = self.queue / name
            p.write_bytes(b"x" * 10)
            ts = time.time() - age
            os.utime(p, (ts, ts))

    def test_jobs(self):
        res = self.run_tool("jde_ube_jobs")
        server = res["server"]
        self.assertEqual(server["datasource"], "Batch - DEMO")
        self.assertEqual([j["JOBNBR"] for j in server["jobs"]], ["102", "101"])
        self.assertEqual(server["jobs"][0]["status"], "error")
        local = res["local"]["runs"]
        self.assertEqual([r["job"] for r in local], ["R55DEMO1_V55DEMO2_D261205_T090000000", "101",
                                                     "R55DEMO1_V55DEMO1_D261204_T090000000"])
        self.assertEqual(len(local[2]["files"]), 2)

    def test_jobs_filters(self):
        res = self.run_tool("jde_ube_jobs", report="R55DEMO1", version="V55DEMO1", days=60, max_rows=1)
        self.assertEqual([j["JOBNBR"] for j in res["server"]["jobs"]], ["101"])
        self.assertEqual(res["server"]["count"], 2)
        self.assertEqual(res["local"]["count"], 2)
        self.assertEqual(len(res["local"]["runs"]), 1)

    def test_launch_journal_shown(self):
        self.run_tool("jde_ube_launch", report="R55DEMO1", version="V55DEMO1")
        with open(self.ctx.work_dir / "ube_launches.jsonl", "a") as f:
            f.write(json.dumps({"id": "x", "phase": "start", "time": "2099-01-01T00:00:00", "report": "R55DEMO1",
                                "version": "V55DEMO3"}) + "\nnot json\n")
        res = self.run_tool("jde_ube_jobs", report="R55DEMO1")
        self.assertEqual(res["launches"][0]["version"], "V55DEMO3")
        self.assertIn("no end recorded", res["launches"][0]["status"])
        self.assertEqual(res["launches"][1]["status"], "done")
        self.assertEqual(self.run_tool("jde_ube_jobs", report="R55DEMO2")["launches"], [])

    def test_server_not_configured_or_refused(self):
        self.ctx = self.context(ube={})
        self.assertIn("batch_datasource", self.run_tool("jde_ube_jobs")["server"]["note"])
        self.allowed = ["Central Objects - *"]
        self.ctx = self.context()
        res = self.run_tool("jde_ube_jobs")
        self.assertIn("not allowed", res["server"]["note"])
        self.assertTrue(res["local"]["runs"])
        self.allowed = ["*"]
        self.ctx = self.context(ube={"batch_datasource": "Batch - OTHER"})
        self.assertIn("error", self.run_tool("jde_ube_jobs")["server"])


class OutputTests(DevCase):
    def setUp(self):
        super().setUp()
        stem = "R55DEMO1_V55DEMO1_D261205_T101112001"
        (self.queue / f"{stem}.pdf").write_bytes(b"%PDF demo")
        (self.queue / f"{stem}.csv").write_bytes(b"a,b\n")
        (self.queue / f"{stem}.log").write_bytes(b"log")
        self.stem = stem

    def check(self, res, name, data):
        self.assertEqual(res["file"], name)
        self.assertEqual(base64.b64decode(res["data_b64"]), data)
        self.assertEqual(res["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(res["size"], len(data))

    def test_by_job_and_file(self):
        self.check(self.run_tool("jde_ube_output", job=self.stem), f"{self.stem}.pdf", b"%PDF demo")
        self.check(self.run_tool("jde_ube_output", job=self.stem.lower(), kind="csv"), f"{self.stem}.csv", b"a,b\n")
        self.check(self.run_tool("jde_ube_output", file=f"{self.stem}.log"), f"{self.stem}.log", b"log")

    def test_refusals(self):
        for args in ({}, {"job": self.stem, "file": "x.pdf"}, {"file": "../secret.pdf"}, {"file": "C:\\x.pdf"},
                     {"file": "missing.pdf"}, {"job": "999"}, {"job": "a/b"}, {"job": self.stem, "kind": "xml"}):
            with self.assertRaises(OpError, msg=str(args)):
                self.run_tool("jde_ube_output", **args)

    def test_no_queue(self):
        self.ctx = self.context(ube={"print_queue": str(self.tmp / "missing")})
        with self.assertRaisesRegex(OpError, "print queue"):
            self.run_tool("jde_ube_output", job=self.stem)


class PrintQueueTests(unittest.TestCase):
    def test_names(self):
        self.assertTrue(ku.LOCAL_RUN.match("R55DEMO1_V55DEMO1_D261205_T101112001.pdf"))
        m = ku.SERVER_FILE.match("R55DEMO1_V55DEMO1_1234_PDF.pdf")
        self.assertEqual(m.group(3), "1234")
        self.assertEqual(ku.print_queue_files(""), [])
        self.assertTrue(ku.safe_name("R55DEMO1_X.pdf"))
        self.assertFalse(ku.safe_name("..pdf"))
        self.assertFalse(ku.safe_name("a/b.pdf"))


class RegistryTests(unittest.TestCase):
    def test_tools_listed_as_contracted(self):
        from jde_runner.features import registry
        r = registry()
        expected = {"jde_bsfn_info": ("read", "model", ""), "jde_spec_export": ("read", "studio", ""),
                    "jde_central_get": ("read", "studio", ""), "jde_versions": ("read", "model", ""),
                    "jde_logs": ("read", "model", ""), "jde_bsfn_call": ("write", "model", "bsfn_call"),
                    "jde_ube_launch": ("write", "model", "ube_launch"), "jde_ube_jobs": ("read", "model", ""),
                    "jde_ube_output": ("read", "studio", "")}
        for name, (access, audience, action) in expected.items():
            s = r[name]
            self.assertEqual((s.access, s.audience, s.action), (access, audience, action), name)
            self.assertEqual(s.schema["type"], "object")
            self.assertIn("wait_seconds", s.schema["properties"])
            for req in s.schema["required"]:
                self.assertIn(req, s.schema["properties"])


if __name__ == "__main__":
    unittest.main()
