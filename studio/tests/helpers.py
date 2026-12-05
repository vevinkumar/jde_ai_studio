from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "studio" / "src", ROOT / "runner" / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

DEMO_PROFILE = ROOT / "profiles" / "demo.profile.json"
FIXTURE = ROOT / "runner" / "tests" / "fixtures" / "demo_db.json"
