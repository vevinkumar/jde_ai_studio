import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import DEMO_PROFILE, EXAMPLE_POLICY
from jde_runner.jobs import JobManager


class JobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_worker_result(self):
        jobs = JobManager(DEMO_PROFILE, EXAMPLE_POLICY, self.tmp, 60)
        job = jobs.submit("jde_count", {"table": "F0010"})
        self.assertTrue(jobs.wait(job, 60))
        self.assertEqual(job.status, "done", job.error)
        self.assertEqual(job.result["count"], 3)

    def test_worker_error(self):
        jobs = JobManager(DEMO_PROFILE, EXAMPLE_POLICY, self.tmp, 60)
        job = jobs.submit("jde_count", {"table": "F9999"})
        jobs.wait(job, 60)
        self.assertEqual(job.status, "failed")
        self.assertIn("F9999", job.error)

    def test_timeout_and_polling(self):
        slow = lambda req, res: [sys.executable, "-c", "import time; time.sleep(5)"]
        jobs = JobManager(DEMO_PROFILE, EXAMPLE_POLICY, self.tmp, 1, command=slow)
        job = jobs.submit("count", {})
        self.assertFalse(jobs.wait(job, 0.1))
        self.assertIn(jobs.get(job.id).status, ("queued", "running"))
        self.assertTrue(jobs.wait(job, 10))
        self.assertEqual(job.status, "failed")
        self.assertIn("stopped after", job.error)

    def test_one_at_a_time(self):
        slow = lambda req, res: [sys.executable, "-c", "import time; time.sleep(0.5)"]
        jobs = JobManager(DEMO_PROFILE, EXAMPLE_POLICY, self.tmp, 10, command=slow)
        a, b = jobs.submit("x", {}), jobs.submit("y", {})
        jobs.wait(b, 10)
        self.assertLessEqual(a.finished, b.started)


if __name__ == "__main__":
    unittest.main()
