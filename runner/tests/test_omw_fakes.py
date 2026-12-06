"""Fakes and helpers for the OMW, DD/UDC, rows and task tests (offline), plus tests of the fakes themselves.

FakeOmw stands in for kernel.omw.OmwSession: PTI calls go through the real refusal check, are recorded and
change the fake backend's tables the way OMW would (project rows, object librarian rows). Local specs and the
save location are PARs kept per object: stage_specs + restore + save, or import + save, make the saved PAR the
installed one, which the verify step reads back.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.helpers import ROOT  # noqa: F401  (puts runner/src on sys.path)

from jde_runner import scope
from jde_runner.config import load_policy, load_profile
from jde_runner.context import Context
from jde_runner.kernel.base import KernelError
from jde_runner.kernel.omw import check_pti_call

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DB = FIXTURES / "build_db.json"
TABLES = json.loads((FIXTURES / "build_tables.json").read_text(encoding="utf-8"))
SCOPE_NAMES = ["R55DEMO*", "F55DEMO*", "V55DEMO*", "P55DEMO*", "B55DEMO*", "Y55DEMO*", "G55DEMO*", "55|DM",
               "55|NW", "55|XX", "DEMO_ORCH_*", "ORC_DEMO*", "DEMO_PAGE_X"]
SCOPE_PROJECTS = ["PRJ100_01", "PRJ100_01N", "PRJ100_01V", "PRJ100_01U", "PRJ100_02"]
OMW = {"save_pathcode": "DEMOSAVE", "save_datasource": "Central Objects - DEMOSAVE", "release": "E920"}


# -- PARs ----------------------------------------------------------------------------------------------------------
def rows_xml(table: str, rows: list[dict]) -> bytes:
    out = [f"<{table}>"]
    for r in rows:
        out.append("<row>" + "".join(f'<col name="{k}">{v}</col>' for k, v in r.items()) + "</row>")
    out.append(f"</{table}>")
    return "".join(out).encode("utf-8")


def gbrspec(lines: int) -> bytes:
    return ("<Event>" + "".join(f'<ERLine n="{i}"/>' for i in range(lines)) + "</Event>").encode()


def zip_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return buf.getvalue()


def ube_specs(obj: str, events: int = 2, lines: int = 3, version: str = "+") -> dict:
    files = {f"RDASPEC/{obj}.{version}.1.0.0.0.0.xml": b"<RDAReport/>",
             f"RDASPEC/{obj}.{version}.3.1.1.0.0.xml": b"<RDASection/>",
             f"RDATEXT/{obj}.{version}.1.0.0.0.0.xml": b"<RDAText/>"}
    for e in range(events):
        files[f"GBRLINK/2.{obj}.{version}.0.{e}.0.xml"] = b"<Link/>"
        files[f"GBRSPEC/EVNEW-{e:04d}.xml"] = gbrspec(lines)
    return files


def make_par(obj: str, funo: str, specs: dict, files: dict | None = None, srclng: str = "",
             f9862: list | None = None) -> bytes:
    content = {"specs.zip": zip_bytes(specs),
               "F9860.xml": rows_xml("F9860", [{"SIOBNM": obj, "SIMD": f"{obj} description", "SIFUNO": funo,
                                                "SISY": "55", "SISRCLNG": srclng, "SIPFX": "D1"}])}
    if f9862 is not None:
        content["F9862.xml"] = rows_xml("F9862", f9862)
    content.update(files or {})
    return zip_bytes(content)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def specs_of(par: bytes) -> bytes:
    return zipfile.ZipFile(io.BytesIO(par)).read("specs.zip")


def with_specs(par: bytes, specs: bytes) -> bytes:
    z = zipfile.ZipFile(io.BytesIO(par))
    files = {n: z.read(n) for n in z.namelist()}
    files["specs.zip"] = specs
    return zip_bytes(files)


# -- table store ---------------------------------------------------------------------------------------------------
class FakeTables:
    """In-memory stand-in for kernel.omw_jdb.JdbTables. Tables with 'columns' check member names (strict
    inserts), the others accept any member."""

    def __init__(self, spec: dict | None = None):
        self.t = copy.deepcopy(spec if spec is not None else TABLES["tables"])
        self.log = []

    def _table(self, table):
        if table not in self.t:
            raise KernelError(f"no header for {table}")
        return self.t[table]

    def columns(self, table):
        cols = self._table(table).get("columns")
        if cols is None:
            raise KernelError(f"no layout for {table}")
        return [tuple(c) for c in cols]

    def key_columns(self, table, index=1):
        keys = self._table(table)["keys"]
        if str(index) not in keys:
            raise KernelError(f"{table} has no index {index}")
        return list(keys[str(index)])

    @staticmethod
    def _norm(v):
        return str(v if v is not None else "").strip()

    def _match(self, row, cols, vals):
        return all(self._norm(row.get(c)) == self._norm(v) for c, v in zip(cols, vals))

    def select(self, table, key_vals, index=1, limit=0):
        cols = self.key_columns(table, index)
        if len(key_vals) > len(cols):
            raise ValueError("too many key values")
        rows = [dict(r) for r in self._table(table)["rows"] if self._match(r, cols, key_vals)]
        return rows[:limit] if limit else rows

    def insert(self, table, values, strict=True):
        t = self._table(table)
        if strict and t.get("columns") is not None:
            known = {c[0] for c in t["columns"]}
            bad = set(values) - known
            if bad:
                raise ValueError(f"{table} has no column {', '.join(sorted(bad))}")
        self.log.append(("insert", table, dict(values)))
        t["rows"].append({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in values.items()})

    def update(self, table, index, key_vals, values):
        cols = self.key_columns(table, index)
        hits = [r for r in self._table(table)["rows"] if self._match(r, cols, key_vals)]
        if not hits:
            raise KernelError(f"no {table} row with key {key_vals}")
        self.log.append(("update", table, list(key_vals), dict(values)))
        hits[0].update(values)

    def delete(self, table, index, key_vals):
        cols = self.key_columns(table, index)
        t = self._table(table)
        self.log.append(("delete", table, list(key_vals)))
        t["rows"] = [r for r in t["rows"] if not self._match(r, cols, key_vals)]


# -- OMW session ---------------------------------------------------------------------------------------------------
class FakeOmw:
    def __init__(self, backend, pathcode_dir: Path):
        self.db = backend._db["tables"]
        self.pathcode_dir = Path(pathcode_dir)
        self.pathcode = "DEMO920"
        self.environment = "DEMO920"
        self.tables = FakeTables()
        self.calls = []                 # (name, args)
        self.rc = {}                    # PTI name -> return code
        self.local = {}                 # object -> PAR of the local specs
        self.saved = {}                 # object -> PAR of the last save
        self.staged = None
        self.save_filter = None         # f(obj, par) -> par, to model a partial save
        self.stage_error = None
        self.versions = {("R55DEMO1", "DEMO0001"): "UBEVER", ("P55DEMO1", "ZJDE0001"): "APPLVER",
                         ("R55DEMO1", "XJDE0001"): "UBEVER"}
        self.version_headers = {("R55DEMO1", "DEMO0001")}
        self.po = {("R55DEMO1", "DEMO0001"): ("T55DEMO1", "00009|Y|7|20250101\x001|T55DEMO1|1|2|3|4\x00\x00"),
                   ("P55DEMO1", "DEMO0001"): ("", "")}
        self.existing_tables = {"F55DEMO2"}
        self.finished = False
        self.udo_checkout_ok = True
        self._ids = 0

    # session facts
    def signed_in(self):
        return {"user": "DEMO", "machine": "DEMOPC"}

    def finish(self):
        self.finished = True

    def _add_row(self, table, **cols):
        names = [c["alias"] for c in self.db[table]["columns"]]
        self.db[table]["rows"].append({n: cols.get(n, "") for n in names})

    # PTI
    def pti(self, name, *args):
        check_pti_call(name)
        self.calls.append((name, args))
        rc = self.rc.get(name, 0)
        if rc:
            return rc
        if name == "ptiOMWCreateSimpleProject":
            self._add_row("F98220", OMWPRJID=args[0], OMWDESC=args[1], OMWPS="21", OMWTYP=args[2])
        elif name == "ptiOMWAddObjectToProject":
            self._add_row("F98222", OMWPRJID=args[0], OMWOBJID=args[1], OMWOT=args[2], OMWUSER="DEMO")
        elif name == "ptiOMWRemoveObjectFromProject":
            t = self.db["F98222"]
            t["rows"] = [r for r in t["rows"] if not (r["OMWPRJID"] == args[0] and r["OMWOBJID"] == args[1])]
        elif name == "ptiOMWCopyOLObject":
            prj, src, dst, desc, otype = args[:5]
            self._add_row("F9860", OBNM=dst, MD=desc, FUNO=otype, SY=args[6])
            self._add_row("F98222", OMWPRJID=prj, OMWOBJID=dst, OMWOT=otype, OMWUSER="DEMO")
        elif name == "ptiOMWRestoreObjectToProject":
            obj = args[1]
            base = self.local.get(obj) or make_par(obj, args[2], {})
            self.local[obj] = with_specs(base, self.staged)
        elif name == "ptiOMWSaveObjectFromProject":
            obj = args[1]
            par = self.local.get(obj)
            if par is None:
                par = self.local[obj] = make_par(obj, args[2], ube_specs(obj, 1, 1))
            self.saved[obj] = self.save_filter(obj, par) if self.save_filter else par
        elif name == "ptiOMWImportObjectToProject":
            self.local[args[1]] = self._import_par
        return 0

    def call_bsfn(self, name, ds):
        raise AssertionError("not used by the fakes")

    def new_task_id(self):
        self._ids += 1
        return f"NEW-TASK-{self._ids:04d}"

    def request_checkout(self, oid, obj, user, pathcode, project, otype, release):
        self.calls.append(("RequestCheckOut", (oid, obj, user, pathcode, project, otype, release)))
        if self.udo_checkout_ok:
            for r in self.db["F9861W"]["rows"]:
                if r["WOBNM"] == obj and r["WOUSER"] in (user, "*PUBLIC"):
                    r["MODCMT"], r["WOSTATUS"], r["WOUSER"] = project, "02", user
            for r in self.db["F98222"]["rows"]:
                if r["OMWPRJID"] == project and r["OMWOBJID"] == obj:
                    r["OMWPOS1"], r["OMWCHS"], r["OMWOST"] = "1", "1", "03"
        return {"rc": 0, "return": 0, "error": "" if self.udo_checkout_ok else "ERR1"}

    # objects
    def repo_get(self, obj, release, datasource):
        self.calls.append(("repo_get", (obj, release, datasource)))
        return self.saved.get(obj)

    def create_ol(self, obj, tabs, release):
        self.calls.append(("create_ol", (obj, release)))
        row = tabs["F9860"][0]
        self._add_row("F9860", OBNM=obj, MD=row.get("SIMD", ""), FUNO=row.get("SIFUNO", ""), SY="55")
        return [f"F9860 {obj}", f"F9861 {obj} {self.pathcode}"]

    def sync_ol(self, obj, tabs):
        self.calls.append(("sync_ol", (obj,)))
        return {}

    def import_par(self, project, obj, otype, release, par):
        self._import_par = par
        return self.pti("ptiOMWImportObjectToProject", project, obj, otype, release)

    def stage_specs(self, zip_path, pathcode, order, deletes, by_type, want):
        self.calls.append(("stage_specs", (pathcode, list(order), {t: sorted(v) for t, v in deletes.items()})))
        if self.stage_error:
            raise KernelError(self.stage_error)
        self.staged = Path(zip_path).read_bytes()
        return {t: [len(deletes.get(t, ())), sum(want.get(t, {}).values())] for t in order}

    def create_version(self, src, sver, dst, dver, desc, no_po=False, po_template=""):
        self.calls.append(("create_version", (src, sver, dst, dver, desc, no_po, po_template)))
        if (dst, dver) in self.versions:
            raise KernelError(f"version {dst}|{dver} already exists")
        if (src, sver) not in self.versions:
            raise KernelError(f"source version {src}|{sver} not found")
        self.versions[(dst, dver)] = self.versions[(src, sver)]
        return self.versions[(src, sver)]

    def put_version_specs(self, report, version, zip_path, keys, backup):
        self.calls.append(("put_version_specs", (report, version, list(keys))))
        if (report, version) not in self.version_headers:
            raise KernelError(f"version {report}|{version} has no local version header record")
        backup(b"\x04\x00\x00\x00OLD!")
        return len(zipfile.ZipFile(zip_path).namelist())

    def version_po(self, report, version):
        self.calls.append(("version_po", (report, version)))
        return self.po.get((report, version))

    def put_version_po(self, report, version, template, text):
        self.calls.append(("put_version_po", (report, version, template, text)))
        if (report, version) not in self.po:
            raise KernelError(f"version {report}|{version} not found")
        self.po[(report, version)] = (template, text)

    def table_exists(self, table):
        return table in self.existing_tables

    def create_table(self, table):
        self.calls.append(("create_table", (table,)))
        self.existing_tables.add(table)
        return 1

    def purge_dd_cache(self, alias):
        self.calls.append(("purge_dd_cache", (alias,)))
        return ["DDDICT: cleared", "DDTEXT: cleared"]

    def pti_names(self):
        return [c[0] for c in self.calls if c[0].startswith("pti")]


# -- context -------------------------------------------------------------------------------------------------------
def make_ctx(test: unittest.TestCase, policy: dict | None = None, omw: dict | None = OMW,
             scope_names=None, scope_projects=None, fake: bool = True, tool: str = "test") -> Context:
    tmp = Path(tempfile.mkdtemp())
    test.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
    profile = {"name": "demo-build", "tools_release": "9.2.26", "backend": "fake", "fake_fixture": str(DB),
               "runner": {"work_dir": str(tmp / "work")}}
    if omw is not None:
        profile["omw"] = omw
    pol = {"mode": "build", "allowed_datasources": ["*"], "write_environments": ["DEMO920"],
           "project_patterns": ["PRJ100_*"], "refused_actions": []}
    pol.update(policy or {})
    (tmp / "profile.json").write_text(json.dumps(profile))
    (tmp / "policy.json").write_text(json.dumps(pol))
    prof = load_profile(tmp / "profile.json")
    prof.work_dir.mkdir(parents=True, exist_ok=True)
    scope.save(prof.work_dir, {"projects": SCOPE_PROJECTS if scope_projects is None else scope_projects,
                               "names": SCOPE_NAMES if scope_names is None else scope_names, "note": "tests"})
    ctx = Context(prof, load_policy(tmp / "policy.json"), tool)
    if fake:
        (tmp / "E920" / "DEMO920").mkdir(parents=True)
        ctx.omw_session = FakeOmw(ctx.backend, tmp / "E920" / "DEMO920")
    test.addCleanup(ctx.close)
    return ctx


def run(ctx, tool: str, **args):
    """Run a tool like the worker does: argument checks, policy check, handler."""
    from jde_runner.mcp.tools import check_args, spec
    from jde_runner.ops import run_tool
    return run_tool(ctx, tool, check_args(spec(tool), args))


class FakeSelfTests(unittest.TestCase):
    def test_fake_tables_prefix_select(self):
        t = FakeTables()
        self.assertEqual(len(t.select("F55DEMO2", ["100"])), 2)
        self.assertEqual(len(t.select("F55DEMO2", ["100", "2"])), 1)
        t.delete("F55DEMO2", 1, ["100"])
        self.assertEqual(len(t.select("F55DEMO2", [])), 1)

    def test_fake_session_refuses_like_the_kernel(self):
        ctx = make_ctx(self)
        with self.assertRaises(KernelError):
            ctx.omw_session.pti("ptiOMWCheckInObjectFromProject", "PRJ100_01", "R55DEMO1", "UBE", "E920")

    def test_par_helpers(self):
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1"))
        self.assertIn("RDASPEC/R55DEMO1.+.1.0.0.0.0.xml", zipfile.ZipFile(io.BytesIO(specs_of(par))).namelist())


if __name__ == "__main__":
    unittest.main()
