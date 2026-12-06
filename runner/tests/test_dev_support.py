"""Offline fakes of the development kernel ports, and a context factory for the dev_read and run tests."""
from __future__ import annotations

import base64
import ctypes as C
import io
import json
import shutil
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from tests.helpers import ROOT  # noqa: F401  (puts runner/src on sys.path)

from jde_runner.config import load_policy, load_profile
from jde_runner.context import Context
from jde_runner.kernel.fake import FakeBackend

DEV_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dev_db.json"


def raw_deflate(data: bytes) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


def blob(value):
    """Fixture BLOB value: {"$xml": text} raw-deflated, {"$zlib": text} zlib stream, {"$b64": data}, or bytes."""
    if isinstance(value, dict):
        if "$xml" in value:
            return raw_deflate(value["$xml"].encode("utf-8"))
        if "$zlib" in value:
            return zlib.compress(value["$zlib"].encode("utf-8"))
        if "$b64" in value:
            return base64.b64decode(value["$b64"])
    return value


def make_par(entries: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return out.getvalue()


class FakeTables:
    def __init__(self, db: dict):
        self.db = db
        self.calls: list[tuple] = []

    def rows(self, table, datasource, where=None, limit=0):
        self.calls.append((table, datasource, dict(where or {})))
        source = self.db.get(datasource)
        if source is None:
            from jde_runner.kernel import KernelError
            raise KernelError(f"cannot open table {table} in data source {datasource!r}")
        out = []
        for r in source.get(table, []):
            if all(str(r.get(k, "")) == str(v) for k, v in (where or {}).items()):
                out.append({k: blob(v) for k, v in r.items()})
                if limit and len(out) >= limit:
                    break
        return out


class FakeSession:
    def __init__(self, pathcodes: dict):
        self.pathcodes = pathcodes

    def environment(self):
        return "DV920"

    def pathcode(self, environment):
        return self.pathcodes.get(environment, "")

    def machine_name(self):
        return "DEMOPC"


def set_numeric(target, text: str) -> None:
    """What ParseNumericString does for plain decimal text."""
    t = text.strip()
    sign = t.startswith("-")
    t = t.lstrip("+-")
    whole, _, frac = t.partition(".")
    digits = (whole + frac).lstrip("0") or "0"
    target.String = digits.encode("ascii")
    target.nLength = len(digits)
    target.nDecimalPosition = len(frac)
    target.Sign = ord("-") if sign else 0


class FakeBsfn:
    """Data structure specs from the fixture; ValidateDemoCode answers like a small validation function."""

    def __init__(self, templates: dict):
        self.templates = templates
        self.calls: list[str] = []

    def ds_template(self, name):
        t = self.templates.get(name)
        return [dict(m, vers_length=0) for m in t] if t is not None else None

    def parse_numeric(self, target, text):
        set_numeric(target, text)

    def call(self, function, ds):
        self.calls.append(function)
        if function != "ValidateDemoCode":
            return {"return_code": 0, "seconds": 0.0, "errors": []}
        if ds.szSystemCode == "00" and ds.szUserDefinedCode.strip() == "MC":
            ds.cErrorCode = "0"
            ds.szDescription = "Demo code " + ds.szUserDefinedCode.strip()
            from jde_runner.kernel.dev_tables import math_numeric_text
            amount = float(math_numeric_text(ds.mnAmount)) * 2
            set_numeric(ds.mnAmount, f"{amount:.2f}")
            ds.idCount = 7
            return {"return_code": 0, "seconds": 0.01, "errors": []}
        ds.cErrorCode = "1"
        return {"return_code": 2, "seconds": 0.01,
                "errors": [{"code": "0002", "member_id": 2, "level": "error", "subtext": "F0005"}]}


class FakeUbe:
    """F983051 PO data from the fixture; a local run writes a PDF and a CSV into the print queue."""

    def __init__(self, podata: dict, queue: Path | None):
        self.podata = podata
        self.queue = queue
        self.launches: list[tuple] = []
        self.result = 1

    def version_po(self, report, version):
        v = self.podata.get(f"{report}|{version}")
        return None if v is None else (v["template"], v["text"])

    def launch_local(self, report, version, environment, machine):
        self.launches.append((report, version, environment, machine))
        if self.result and self.queue is not None:
            stem = f"{report}_{version}_D261205_T101112{len(self.launches):03d}"
            (self.queue / f"{stem}.pdf").write_bytes(b"%PDF-1.4 demo")
            (self.queue / f"{stem}.csv").write_text("CO,NAME\n00001,Demo\n")
        return self.result


class DevFakeBackend(FakeBackend):
    def __init__(self, fixture: Path, queue: Path | None = None):
        super().__init__(fixture)
        self.ports = {
            "tables": FakeTables(self._db.get("spec_tables", {})),
            "session": FakeSession({"DV920": "DV920", "PY920": "PY920"}),
            "bsfn": FakeBsfn(self._db.get("templates", {})),
            "ube": FakeUbe(self._db.get("podata", {}), queue),
        }

    def kernel_port(self, name):
        return self.ports.get(name)


class DevCase(unittest.TestCase):
    """A temp client folder (system/bin64, path code include folders, print queue, logs) and a context."""

    mode = "build"
    write_environments = ["DV920"]
    allowed = ["Central Objects - *", "Batch - *"]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.client = self.tmp / "E1"
        (self.client / "system" / "bin64").mkdir(parents=True)
        (self.client / "system" / "include").mkdir(parents=True)
        (self.client / "DV920" / "include").mkdir(parents=True)
        (self.client / "DV920" / "include64").mkdir(parents=True)
        (self.client / "logs").mkdir()
        self.queue = self.client / "PrintQueue"
        self.queue.mkdir()
        self.ctx = self.context()

    def profile_data(self) -> dict:
        return {"name": "dev-test", "tools_release": "9.2.26", "backend": "fake", "fake_fixture": str(DEV_FIXTURE),
                "client": {"system_bin": str(self.client / "system" / "bin64")},
                "runner": {"work_dir": str(self.tmp / "work"), "job_timeout_seconds": 600},
                "ube": {"batch_datasource": "Batch - DEMO"},
                "dev": {"jde_ini": str(self.tmp / "jde.ini")}}

    def context(self, **profile_changes) -> Context:
        data = self.profile_data()
        for k, v in profile_changes.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
        (self.tmp / "profile.json").write_text(json.dumps(data))
        (self.tmp / "policy.json").write_text(json.dumps({
            "mode": self.mode, "allowed_datasources": self.allowed, "write_environments": self.write_environments,
            "project_patterns": ["PRJ100_*"]}))
        profile = load_profile(self.tmp / "profile.json")
        policy = load_policy(self.tmp / "policy.json")
        self.backend = DevFakeBackend(DEV_FIXTURE, self.queue)
        return Context(profile, policy, "test", _backend=self.backend)

    def run_tool(self, name, **args):
        from jde_runner.ops import run_tool
        return run_tool(self.ctx, name, args)

    def header(self, folder: Path, name: str, text: str) -> Path:
        p = folder / name
        p.write_text(text, encoding="latin-1")
        return p


DEMO_HEADER = """/* Business function header */
#ifndef __B55DEMO1_H
#define __B55DEMO1_H

/* Data structure for ValidateDemoCode */
typedef struct tagDSD55DEMO1
{
   JCHAR              szSystemCode[5];            /* SY */
   JCHAR              szUserDefinedCode[11];      // KY
   JCHAR              cErrorCode;
   MATH_NUMERIC       mnAmount;
   JDEDATE            jdDate;
   ID                 idCount;
   JCHAR              szDescription[31];
   void               *pReserved;
} DSD55DEMO1, *LPDSD55DEMO1;

typedef struct tagDSD55DEMO1A
{
   JCHAR              szOther[3];
} DSD55DEMO1A;
#endif
"""


def sizeof_wchar() -> int:
    return C.sizeof(C.c_wchar)
