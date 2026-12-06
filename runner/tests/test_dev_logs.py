import datetime as dt
import os
import time
import unittest

from tests.test_dev_support import DevCase

from jde_runner.context import OpError
from jde_runner.kernel import logs

JDE_LOG = """1234/5678 MAIN_THREAD                         Fri Dec  4 17:55:37.252000\tjdeinit.c368
\tOPENSSL: initialised

1234/5678 WRK:Starting jdeCallObject              Sat Dec  5 09:10:11.100000\tjdb_ctl.c4321
\tJDB9900401 - Failed to initialize db request
\tsecond line

"""
DEBUG_LOG = ("Dec  5 09:10:12.222000 - 1234/5678 MAIN_THREAD  Calling Business function ValidateDemoCode\n"
             "Dec  5 09:10:12.300000 - 1234/5678 MAIN_THREAD  Return value is 0 for ValidateDemoCode\n")
UBE_LOG = ("Dec  5 10:11:12.000000 - --UBE--[2]-- InitSection for Demo Section\n"
           "Dec  5 10:11:13.500000 - --UBE--[6]-- SELECT * FROM TESTDTA.F55DEMO1\n"
           "Dec  5 10:11:14.000000 - --UBE--[1]-- Error: Unable to open table\n")
INI = """[DEBUG]
Output=NONE
JobFile={job}
DebugFile={dbg}
LEVEL=BSFN,EVENTS
; Output=FILE
[UBE]
UBEDebugLevel=6
UBESaveLogFile=1
"""


class LogsTests(DevCase):
    def setUp(self):
        super().setUp()
        self.logdir = self.client / "logs"
        (self.tmp / "jde.ini").write_text(INI.format(job=self.logdir / "jde.log", dbg=self.logdir / "jdedebug.log"))
        self.write(self.logdir / "jde.log", JDE_LOG)
        self.write(self.logdir / "jdedebug.log", DEBUG_LOG)
        self.write(self.logdir / "empty.log", "")
        self.write(self.queue / "R55DEMO1_V55DEMO1_D261205_T101112000.log", UBE_LOG)

    def write(self, path, text, when=dt.datetime(2026, 12, 5, 12, 0)):
        path.write_text(text)
        ts = time.mktime(when.timetuple())
        os.utime(path, (ts, ts))

    def test_settings(self):
        st = self.run_tool("jde_logs", action="settings")
        self.assertTrue(st["ini_found"])
        self.assertEqual(st["log_dir"], str(self.logdir))
        self.assertEqual((st["debug_output"], st["jdedebug"], st["ube_debug_level"]), ("NONE", False, 6))
        self.assertEqual(st["debug_level"], "BSFN,EVENTS")
        self.assertEqual(st["ube_log_dir"], str(self.queue))

    def test_settings_without_ini(self):
        (self.tmp / "jde.ini").unlink()
        st = self.run_tool("jde_logs", action="settings")
        self.assertFalse(st["ini_found"])
        self.assertEqual(st["log_file"], str(self.logdir / "jde.log"))

    def test_print_queue_from_profile(self):
        self.ctx = self.context(ube={"print_queue": str(self.tmp / "pq")})
        self.assertEqual(self.run_tool("jde_logs", action="settings")["ube_log_dir"], str(self.tmp / "pq"))

    def test_files(self):
        res = self.run_tool("jde_logs", action="files")
        names = [f["file"] for f in res["files"]]
        self.assertEqual(sorted(names), ["R55DEMO1_V55DEMO1_D261205_T101112000.log", "jde.log", "jdedebug.log"])
        kinds = {f["file"]: f["kind"] for f in res["files"]}
        self.assertEqual(kinds["R55DEMO1_V55DEMO1_D261205_T101112000.log"], "ube")
        self.assertIn("empty.log", [f["file"] for f in self.run_tool("jde_logs", action="files", all=True)["files"]])
        self.assertEqual(len(self.run_tool("jde_logs", action="files", max_items=1)["files"]), 1)

    def test_show_jde_log(self):
        res = self.run_tool("jde_logs", action="show")
        self.assertEqual(res["files"], ["jde.log"])
        self.assertEqual(res["count"], 2)
        last = res["entries"][-1]
        self.assertEqual((last["time"], last["pid"], last["source"]), ("2026-12-05T09:10:11.100", 1234, "jdb_ctl.c4321"))
        self.assertEqual(last["text"], "JDB9900401 - Failed to initialize db request\nsecond line")
        self.assertEqual(res["entries"][0]["thread"], "MAIN_THREAD")

    def test_show_filters(self):
        res = self.run_tool("jde_logs", action="show", errors=True)
        self.assertEqual(res["count"], 1)
        res = self.run_tool("jde_logs", action="show", grep="openssl")
        self.assertEqual(res["count"], 1)
        res = self.run_tool("jde_logs", action="show", since="2026-12-05T00:00")
        self.assertEqual(res["count"], 1)
        res = self.run_tool("jde_logs", action="show", max_entries=1)
        self.assertTrue(res["truncated"])
        res = self.run_tool("jde_logs", action="show", debug=True, grep="Business function")
        self.assertEqual(res["entries"][0]["file"], "jdedebug.log")
        with self.assertRaisesRegex(OpError, "regular expression"):
            self.run_tool("jde_logs", action="show", grep="(")
        with self.assertRaisesRegex(OpError, "30m, 2h"):
            self.run_tool("jde_logs", action="show", since="yesterday")

    def test_show_one_file(self):
        res = self.run_tool("jde_logs", action="show", file="R55DEMO1_V55DEMO1_D261205_T101112000.log")
        self.assertEqual([e["level"] for e in res["entries"]], [2, 6, 1])
        self.assertEqual(res["entries"][1]["text"], "SELECT * FROM TESTDTA.F55DEMO1")
        for bad in ("../jde.ini", "..", "C:\\x.log", "nope.log"):
            with self.assertRaises(OpError):
                self.run_tool("jde_logs", action="show", file=bad)

    def test_ini_not_changed(self):
        before = (self.tmp / "jde.ini").read_bytes()
        for action in ("settings", "files", "show"):
            self.run_tool("jde_logs", action=action)
        self.assertEqual((self.tmp / "jde.ini").read_bytes(), before)


class ParseTests(unittest.TestCase):
    def test_year_rollover_and_since(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "jde.log")
            with open(p, "w") as f:
                f.write("Dec 31 23:59:59.000000 - 1/2 T  old\nJan  1 00:00:01.000000 - 1/2 T  new\nloose line\n")
            ts = time.mktime(dt.datetime(2027, 1, 1, 1, 0).timetuple())
            os.utime(p, (ts, ts))
            entries = logs.parse(p)
            self.assertEqual(entries[0]["time"].year, 2026)
            self.assertEqual(entries[1]["time"].year, 2027)
            self.assertTrue(entries[1]["text"].endswith("new\nloose line"))
        now = dt.datetime(2026, 12, 5, 12, 0)
        self.assertEqual(logs.since_time("30m", now), dt.datetime(2026, 12, 5, 11, 30))
        self.assertEqual(logs.since_time("2d", now), dt.datetime(2026, 12, 3, 12, 0))
        self.assertIsNone(logs.since_time(""))

    def test_large_file_tail(self):
        import tempfile
        old = logs.TAIL_BYTES
        logs.TAIL_BYTES = 200
        try:
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "jdedebug.log")
                with open(p, "w") as f:
                    for i in range(20):
                        f.write(f"Dec  5 10:00:{i:02d}.000000 - 1/2 T  line {i}\n")
                entries = logs.parse(p)
                self.assertLess(len(entries), 20)
                self.assertTrue(entries[-1]["text"].endswith("line 19"))
                self.assertTrue(entries[0]["partial_file"])
                self.assertIn("line ", entries[0]["text"])
        finally:
            logs.TAIL_BYTES = old


if __name__ == "__main__":
    unittest.main()
