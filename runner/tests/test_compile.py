import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tests.test_app_run import config

from jde_runner import scope as scope_mod
from jde_runner.context import Context, OpError
from jde_runner.features import compile as feature
from jde_runner.kernel.compile import (CompileError, classify, kind_of, output_of, prune_backups, resolve_dll,
                                       trigger_library, write_cmdfile)
from jde_runner.mcp.tools import public_list
from jde_runner.ops import run_tool


class PieceTests(unittest.TestCase):
    def test_libraries_and_kinds(self):
        self.assertEqual([trigger_library(t) for t in ("F0101", "F4211", "F550006", "F9860")],
                         ["JDBTRG1", "JDBTRG2", "JDBTRG3", "JDBTRG4"])
        self.assertEqual(kind_of("BSFN", "NER"), "ner")
        self.assertEqual(kind_of("BSFN", "C"), "c")
        self.assertEqual(kind_of("TBLE", ""), "ter")
        with self.assertRaises(CompileError):
            kind_of("APPL", "")
        self.assertEqual(resolve_dll({"B5500001": {"kind": "c", "dll": "CCUST"},
                                      "N5500001": {"kind": "ner", "dll": "ccust"}}), "CCUST")
        with self.assertRaisesRegex(CompileError, "different libraries"):
            resolve_dll({"B5500001": {"kind": "c", "dll": "CCUST"}, "F550006": {"kind": "ter"}})
        with self.assertRaisesRegex(CompileError, "SIPARDLL"):
            resolve_dll({"B5500001": {"kind": "c", "dll": ""}})

    def test_cmdfile_is_ansi_crlf(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "work" / "cmdfile.txt"
            write_cmdfile(f, "CCUST", ["B5500001", "N5500001"])
            self.assertEqual(f.read_bytes(), b"GL\r\nCCUST:B5500001\r\nCCUST:N5500001\r\n")

    def test_classify_build_output(self):
        self.assertIsNone(classify("== window: Function Builder Loading"))
        self.assertEqual(classify("== window: BusBuild\n-- output:\nBuilt successfully\n0 error(s)"), "success")
        self.assertEqual(classify("== window: BusBuild\n-- output:\nB5500001.c(12): error\n1 error(s)"), "error")
        self.assertEqual(classify("== window: BusBuild\n== window: BusBuild Error"), None)
        self.assertEqual(classify("== window: BusBuild\n== window: Missing object\ntext | 0x8081"), "dialog")
        self.assertEqual(output_of("== window: BusBuild\n-- output:\nok"), "ok")

    def test_prune_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(5):
                (Path(tmp) / f"CCUST.dll.2026120600000{n}.bak").write_text("x")
            (Path(tmp) / "CCUST.dll.other.bak").write_text("x")
            pruned = prune_backups(Path(tmp), "CCUST", keep=3)
            self.assertEqual(len(pruned), 2)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir())[:3],
                             ["CCUST.dll.20261206000002.bak", "CCUST.dll.20261206000003.bak",
                              "CCUST.dll.20261206000004.bak"])


class FakeToolchain:
    def __init__(self, fail_compile=None, status="success"):
        self.fail_compile, self.status, self.calls = fail_compile, status, []

    def compile(self, member):
        self.calls.append(("compile", member))
        if member == self.fail_compile:
            raise CompileError(f"compile failed for {member} (rc 2):\nerror C2065")
        return "ok"

    def link(self, dll, members):
        self.calls.append(("link", dll, tuple(members)))
        return {"dll": f"X:\\DV\\bin64\\{dll}.dll", "status": self.status, "relinked": self.status == "success",
                "output": "Built successfully"}


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.prepared = None
        self.chain = FakeToolchain()
        feature.PREPARE = lambda ctx, args: dict(self.prepared, members={
            m: {"kind": "ner" if m.startswith("N") else "c"} for m in args["members"]})
        feature.TOOLCHAIN = lambda prepared, cfg: self.chain
        self.prepared = {"environment": "DEMO920", "pathcode": "DV920", "pathcode_dir": "X:\\DV920",
                         "system_dir": "X:\\system", "dll": "CCUST", "generated": ["x:\\dv920\\source64\\n5500001.c"]}

    def tearDown(self):
        feature.PREPARE = feature.TOOLCHAIN = feature.GENERATE = None

    def ctx(self, compile_section=True, **cfg):
        profile, policy = config(extended=cfg.pop("extended", ("busbuild",)), **cfg)
        if compile_section:
            object.__setattr__(profile, "sections", dict(profile.sections or {}, compile={"vcvars": "C:\\vc.bat"}))
        return Context(profile, policy, "jde_compile")

    def test_listed_only_when_switched_on(self):
        self.assertIn("jde_compile", {t["name"] for t in public_list(config(extended=("busbuild",))[1])})
        self.assertNotIn("jde_compile", {t["name"] for t in public_list(config(extended=("app_run",))[1])})
        with self.assertRaisesRegex(OpError, "'busbuild'"):
            run_tool(self.ctx(extended=()), "jde_compile", {"members": ["B5500001"]})

    def test_build(self):
        res = run_tool(self.ctx(), "jde_compile", {"members": ["b5500001", "N5500001", "B5500001"]})
        self.assertTrue(res["ok"])
        self.assertEqual(self.chain.calls, [("compile", "B5500001"), ("compile", "N5500001"),
                                            ("link", "CCUST", ("B5500001", "N5500001"))])
        self.assertEqual(res["members"], {"B5500001": "c", "N5500001": "ner"})
        self.assertIn("jde_bsfn_call", res["next"])

    def test_link_only_and_failures(self):
        res = run_tool(self.ctx(), "jde_compile", {"members": ["B5500001"], "compile": False})
        self.assertEqual(self.chain.calls, [("link", "CCUST", ("B5500001",))])
        self.chain = FakeToolchain(fail_compile="B5500001")
        res = run_tool(self.ctx(), "jde_compile", {"members": ["B5500001"]})
        self.assertFalse(res["ok"])
        self.assertIn("C2065", res["error"])
        self.chain = FakeToolchain(status="error")
        self.assertFalse(run_tool(self.ctx(), "jde_compile", {"members": ["B5500001"]})["ok"])

    def test_settings_and_mode(self):
        with self.assertRaisesRegex(OpError, "vcvars64.bat"):
            run_tool(self.ctx(compile_section=False), "jde_compile", {"members": ["B5500001"]})
        with self.assertRaisesRegex(OpError, "read-only"):
            run_tool(self.ctx(mode="read"), "jde_compile", {"members": ["B5500001"]})
        with self.assertRaisesRegex(OpError, "bad member"):
            run_tool(self.ctx(), "jde_compile", {"members": ["B55-1"]})

    def test_prepare_checks_scope_and_object_librarian(self):
        generated = []
        feature.GENERATE = lambda ctx, p, m, k, d: generated.append((m, k, d)) or [f"{p}\\{m}.c"]
        ctx = self.ctx()
        with self.assertRaisesRegex(OpError, "not in the confirmed scope"):
            feature.prepare(ctx, {"members": ["F550006"]})
        ctx.profile.work_dir.mkdir(parents=True, exist_ok=True)
        scope_mod.save(ctx.profile.work_dir, {"projects": ["PRJ100_01"], "names": ["F55*", "B55*"]})
        with self.assertRaisesRegex(OpError, "not in the object librarian"):
            feature.prepare(ctx, {"members": ["B5599999"]})
        ctx.backend.system_bin = str(Path(tempfile.mkdtemp()) / "system" / "bin64")
        with mock.patch.object(feature, "session_pathcode", lambda c: "DV920"):
            res = feature.prepare(ctx, {"members": ["F550006"]})
        self.assertEqual(res["dll"], "JDBTRG3")
        self.assertEqual(res["members"]["F550006"]["kind"], "ter")
        self.assertTrue(res["pathcode_dir"].endswith("DV920"))
        self.assertEqual(generated, [("F550006", "ter", "Business Unit Master Extension")])
        ctx.close()

    def test_prepare_runs_in_its_own_process(self):
        ctx = self.ctx()
        ctx.profile.work_dir.mkdir(parents=True, exist_ok=True)
        scope_mod.save(ctx.profile.work_dir, {"projects": ["PRJ100_01"], "names": ["F55*"]})
        with self.assertRaisesRegex(OpError, "jdb backend of a signed-in fat client"):
            feature._prepare_in_child(ctx, {"members": ["F550006"]})
        with self.assertRaisesRegex(OpError, "not in the confirmed scope"):
            feature._prepare_in_child(ctx, {"members": ["B5500001"]})


if __name__ == "__main__":
    unittest.main()
