from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "runner" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

FIXTURE = ROOT / "runner" / "tests" / "fixtures" / "demo_db.json"
DEMO_PROFILE = ROOT / "profiles" / "demo.profile.json"
EXAMPLE_PROFILE = ROOT / "profiles" / "example.profile.json"
EXAMPLE_POLICY = ROOT / "profiles" / "example.policy.json"


def reader(row_cap: int = 1000):
    from jde_runner.kernel.fake import FakeBackend
    from jde_runner.query import Reader
    return Reader(FakeBackend(FIXTURE), row_cap)
