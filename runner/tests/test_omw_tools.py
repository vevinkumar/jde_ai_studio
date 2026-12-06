"""OMW tools end to end on the fake backend and the fake OMW session."""
import io
import unittest
import zipfile
from pathlib import Path

from tests.test_omw_fakes import (b64, gbrspec, make_ctx, make_par, run, sha, ube_specs, zip_bytes)

from jde_runner.context import OpError
from jde_runner.mcp.tools import ArgError, public_list


def par_args(par: bytes, **extra) -> dict:
    return dict(par_b64=b64(par), sha256=sha(par), **extra)


class ListingTests(unittest.TestCase):
    def test_tools_listed_by_mode_and_audience(self):
        ctx = make_ctx(self)
        model = {t["name"]: t for t in public_list(ctx.policy)}
        studio = {t["name"]: t for t in public_list(ctx.policy, include_studio=True)}
        for name in ("jde_omw_projects", "jde_omw_project_create", "jde_omw_add_object", "jde_omw_save",
                     "jde_omw_copy", "jde_omw_version_create", "jde_omw_udo_move", "jde_omw_generate_table"):
            self.assertIn(name, model)
        for name in ("jde_omw_restore_par", "jde_omw_version_specs"):
            self.assertNotIn(name, model)
            self.assertFalse(studio[name]["annotations"]["readOnlyHint"])
        self.assertTrue(model["jde_omw_projects"]["annotations"]["readOnlyHint"])
        read = make_ctx(self, policy={"mode": "read"})
        self.assertNotIn("jde_omw_save", {t["name"] for t in public_list(read.policy)})

    def test_read_mode_and_refused_actions(self):
        ctx = make_ctx(self, policy={"mode": "read"})
        with self.assertRaisesRegex(OpError, "read-only"):
            run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO1", type="UBE")
        ctx = make_ctx(self, policy={"refused_actions": ["save"]})
        with self.assertRaisesRegex(OpError, "refuses 'save'"):
            run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO1", type="UBE")
        self.assertEqual(ctx.omw_session.calls, [])


class ProjectTests(unittest.TestCase):
    def test_projects(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_projects", prefix="prj100")
        names = [p["project"] for p in res["projects"]]
        self.assertEqual(names, ["PRJ1000", "PRJ100_01", "PRJ100_01N", "PRJ100_01U", "PRJ100_01V"])
        self.assertEqual(res["next_convention_projects"]["projects"]["build"], "PRJ100_02")
        self.assertEqual(res["next_free"], "PRJ1001")
        n = next(p for p in res["projects"] if p["project"] == "PRJ100_01N")
        bad = [o for o in n["objects"] if "misplaced" in o]
        self.assertEqual([o["OMWOBJID"] for o in bad], ["R55DEMO2"])
        self.assertIn("PRJ100_01", bad[0]["misplaced"])
        with self.assertRaises(OpError):
            run(ctx, "jde_omw_projects", prefix="x")

    def test_project_create(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_project_create", project="prj100_02", description="Demo follow-up change")
        self.assertTrue(res["created"])
        name, args = ctx.omw_session.calls[-1]
        self.assertEqual(name, "ptiOMWCreateSimpleProject")
        self.assertEqual(len(args), 17)
        self.assertEqual(args[:6], ("PRJ100_02", "Demo follow-up change", "02", "11", "55", "E920"))
        self.assertTrue(ctx.omw_session.finished)

    def test_project_create_refusals(self):
        ctx = make_ctx(self)
        with self.assertRaisesRegex(OpError, "already exists"):
            run(ctx, "jde_omw_project_create", project="PRJ100_01", description="x")
        with self.assertRaisesRegex(OpError, "not in the confirmed scope"):
            run(ctx, "jde_omw_project_create", project="PRJ100_03", description="x")
        with self.assertRaisesRegex(OpError, "project patterns"):
            run(ctx, "jde_omw_project_create", project="OTHER_01", description="x")
        ctx = make_ctx(self, scope_projects=["PRJ100_X"])
        with self.assertRaisesRegex(OpError, "naming convention"):
            run(ctx, "jde_omw_project_create", project="PRJ100_X", description="x")
        ctx = make_ctx(self, omw=None)
        with self.assertRaisesRegex(OpError, "omw section needs save_pathcode, save_datasource, release"):
            run(ctx, "jde_omw_project_create", project="PRJ100_02", description="x")
        ctx = make_ctx(self, policy={"write_environments": ["OTHER920"]})
        with self.assertRaisesRegex(OpError, "not allowed in environment DEMO920"):
            run(ctx, "jde_omw_project_create", project="PRJ100_02", description="x")
        ctx = make_ctx(self)
        ctx.omw_session.rc["ptiOMWCreateSimpleProject"] = 5
        with self.assertRaisesRegex(OpError, "rc 5"):
            run(ctx, "jde_omw_project_create", project="PRJ100_02", description="x")

    def test_add_object(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_add_object", project="PRJ100_01", object="f55demo2", type="TBLE")
        self.assertTrue(res["added"])
        self.assertEqual(ctx.omw_session.calls[-1], ("ptiOMWAddObjectToProject",
                                                     ("PRJ100_01", "F55DEMO2", "TBLE", "E920")))
        again = run(ctx, "jde_omw_add_object", project="PRJ100_01", object="F55DEMO2", type="TBLE")
        self.assertFalse(again["added"])
        self.assertTrue(run(ctx, "jde_omw_add_object", project="PRJ100_01N", object="55|NW", type="UDC")["added"])
        self.assertTrue(run(ctx, "jde_omw_add_object", project="PRJ100_01", object="R55DEMO1|DEMO0002",
                            type="UBEVER")["added"])

    def test_add_object_refusals(self):
        ctx = make_ctx(self)
        cases = [(dict(project="PRJ100_01N", object="R55DEMO1|DEMO0002", type="UBEVER"), "belong in PRJ100_01 "),
                 (dict(project="PRJ100_01", object="55|NW", type="UDC"), "belong in PRJ100_01N"),
                 (dict(project="PRJ100_01", object="R0006P", type="UBE"), "not a custom object name"),
                 (dict(project="PRJ100_01", object="R56OTHER", type="UBE"), "not in the confirmed scope"),
                 (dict(project="PRJ100_01N", object="54|NW", type="UDC"), "not a custom system code"),
                 (dict(project="PRJ100_01N", object="55|QQ", type="UDC"), "not in the confirmed scope"),
                 (dict(project="PRJ100_01", object="R55DEMO1", type="UBEVER"), "OBJECT|VERSION")]
        for args, msg in cases:
            with self.assertRaises(OpError, msg=str(args)) as cm:
                run(ctx, "jde_omw_add_object", **args)
            self.assertIn(msg.strip(), str(cm.exception))
        with self.assertRaisesRegex(ArgError, "must be one of"):
            run(ctx, "jde_omw_add_object", project="PRJ100_01U", object="ORC_DEMO0001", type="ORCH")
        self.assertEqual(ctx.omw_session.pti_names(), [])

    def test_save(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO1", type="UBE")
        self.assertTrue(res["saved"])
        self.assertEqual(res["save_location"], "DEMOSAVE")
        with self.assertRaisesRegex(OpError, "not an object of project"):
            run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO2", type="UBE")
        ctx.omw_session.rc["ptiOMWSaveObjectFromProject"] = 1
        with self.assertRaisesRegex(OpError, "failed \\(OMW rc 1\\)"):
            run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO1", type="UBE")

    def test_copy(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_copy", project="PRJ100_01", source="R0006P", target="R55DEMO3", type="UBE",
                  description="Demo copy")
        self.assertTrue(res["copied"] and res["in_project"])
        self.assertEqual(ctx.omw_session.calls[-1], ("ptiOMWCopyOLObject", (
            "PRJ100_01", "R0006P", "R55DEMO3", "Demo copy", "UBE", "E920", "55", "55", "")))
        with self.assertRaisesRegex(OpError, "already exists"):
            run(ctx, "jde_omw_copy", project="PRJ100_01", source="R0006P", target="R55DEMO1", type="UBE",
                description="x")
        with self.assertRaisesRegex(OpError, "is not a TBLE object"):
            run(ctx, "jde_omw_copy", project="PRJ100_01", source="R0006P", target="F55DEMO7", type="TBLE",
                description="x")
        with self.assertRaisesRegex(ArgError, "must be one of"):
            run(ctx, "jde_omw_copy", project="PRJ100_01", source="B55DEMO2", target="B55DEMO7", type="BSFN",
                description="x")


class RestoreTests(unittest.TestCase):
    def test_restore_existing_report(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        s.saved["R55DEMO1"] = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", 1, 1))
        s.local["R55DEMO1"] = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", 1, 2))
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", events=3, lines=4))
        res = run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="UBE", **par_args(par))
        self.assertTrue(res["verified"])
        self.assertFalse(res["created"])
        self.assertEqual(res["loaded"]["GBRSPEC"], {"par": [3, 12], "loaded": [3, 12]})
        self.assertNotIn("needs_build", res)
        self.assertEqual([Path(b).name.split("_", 3)[-1] for b in res["backups"]],
                         ["previous_save.par", "before_restore.par"])
        for b in res["backups"]:
            self.assertTrue(Path(b).is_file())
            self.assertTrue(Path(b).is_relative_to(ctx.work_dir))
        stage = next(c for c in s.calls if c[0] == "stage_specs")[1]
        self.assertEqual(stage[0], "DEMOSAVE")
        self.assertEqual(stage[1][0], "GBRSPEC")
        gbrspec_keys = {k[0] for k in stage[2]["GBRSPEC"]}
        self.assertEqual(gbrspec_keys, {"EVNEW-0000", "EVNEW-0001", "EVNEW-0002", "EVOLD-0001", "EVOLD-0002"})
        self.assertEqual(s.pti_names(), ["ptiOMWSaveObjectFromProject", "ptiOMWRestoreObjectToProject",
                                         "ptiOMWSaveObjectFromProject"])
        self.assertEqual([c[1][2] for c in s.calls if c[0] == "repo_get"], ["Central Objects - DEMOSAVE"] * 3)
        self.assertTrue(s.finished)
        self.assertEqual(list(ctx.work_dir.glob("*_specs.zip")), [])

    def test_restore_detects_a_partial_load(self):
        ctx = make_ctx(self)
        s = ctx.omw_session

        def partial(obj, saved):
            if not any(c[0] == "ptiOMWRestoreObjectToProject" for c in s.calls):
                return saved
            return make_par(obj, "UBE", ube_specs(obj, events=1, lines=4))
        s.save_filter = partial
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", events=3, lines=4))
        with self.assertRaises(OpError) as cm:
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="UBE", **par_args(par))
        msg = str(cm.exception)
        self.assertIn("incomplete", msg)
        self.assertIn("GBRSPEC: PAR 3 files / 12 records, loaded 1 / 4", msg)
        self.assertIn("before_restore.par", msg)

    def test_stage_failure_leaves_local_specs(self):
        ctx = make_ctx(self)
        ctx.omw_session.stage_error = "DEMOSAVE GBRSPEC: 5 of the PAR's 12 records inserted"
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1", events=3, lines=4))
        with self.assertRaisesRegex(OpError, "local specs are unchanged.*jde_omw_save R55DEMO1 UBE"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="UBE", **par_args(par))
        self.assertNotIn("ptiOMWRestoreObjectToProject", ctx.omw_session.pti_names())

    def test_restore_refusals(self):
        ctx = make_ctx(self)
        par = make_par("R55DEMO1", "UBE", ube_specs("R55DEMO1"))
        with self.assertRaisesRegex(OpError, "SHA-256 mismatch"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="UBE",
                par_b64=b64(par), sha256=sha(b"other"))
        with self.assertRaisesRegex(OpError, "not one row of R55DEMO2"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO2", type="UBE", **par_args(par))
        with self.assertRaisesRegex(OpError, "is a UBE object, not APPL"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="APPL", **par_args(par))
        new = make_par("R55DEMO7", "UBE", ube_specs("R55DEMO7"))
        with self.assertRaisesRegex(OpError, "create it first with jde_omw_copy"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO7", type="UBE", **par_args(new))
        other = make_par("R55DEMO2", "UBE", ube_specs("R55DEMO2"))
        with self.assertRaisesRegex(OpError, "add it with jde_omw_add_object"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO2", type="UBE", **par_args(other))
        with self.assertRaisesRegex(OpError, "files_b64 is only for business functions"):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="R55DEMO1", type="UBE",
                files_b64={"R55DEMO1.c": b64(b"x")}, **par_args(par))
        with self.assertRaisesRegex(OpError, "belong in PRJ100_01 "):
            run(ctx, "jde_omw_restore_par", project="PRJ100_01N", object="R55DEMO1", type="UBE", **par_args(par))
        self.assertEqual(ctx.omw_session.pti_names(), [])

    def test_restore_table_places_headers_and_reports_table_event_rules(self):
        ctx = make_ctx(self)
        specs = {"DDTABL/F55DEMO1.xml": b"<x/>", "DDCLMN/F55DEMO1.MCU.xml": b"<x/>",
                 "GBRLINK/3.F55DEMO1..0.0.0.xml": b"<x/>", "GBRSPEC/EVTER-0001.xml": gbrspec(2)}
        par = make_par("F55DEMO1", "TBLE", specs, files={"include/F55DEMO1.h": b"typedef h",
                                                         "include64/F55DEMO1.h": b"typedef h64"})
        res = run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="F55DEMO1", type="TBLE", **par_args(par))
        self.assertTrue(res["verified"])
        self.assertEqual(res["needs_build"]["kind"], "table event rules")
        pc = ctx.omw_session.pathcode_dir
        self.assertEqual((pc / "include64" / "f55demo1.h").read_bytes(), b"typedef h64")
        self.assertEqual(len(res["files"]), 2)

    def test_create_new_business_function(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        par = make_par("B55DEMO1", "BSFN", {"BUSFUNC/DemoFunction.xml": b"<BusFunc/>"}, srclng="C",
                       files={"source/B55DEMO1.c": b"int x;", "include/B55DEMO1.h": b"proto"},
                       f9862=[{"SIOBNM": "B55DEMO1", "SIFCTNM": "DemoFunction", "SIDSTNM": "D55DEMO1"}])
        res = run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="B55DEMO1", type="BSFN",
                  files_b64={"include64/B55DEMO1.h": b64(b"proto64")}, **par_args(par))
        self.assertTrue(res["created"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["needs_build"]["kind"], "C business function")
        self.assertEqual(s.pti_names(), ["ptiOMWAddObjectToProject", "ptiOMWImportObjectToProject",
                                         "ptiOMWSaveObjectFromProject"])
        self.assertEqual(s.calls[0][0], "create_ol")
        self.assertEqual((s.pathcode_dir / "source" / "b55demo1.c").read_bytes(), b"int x;")
        self.assertEqual((s.pathcode_dir / "include64" / "b55demo1.h").read_bytes(), b"proto64")
        self.assertEqual(res["backups"], [])

    def test_restore_existing_business_function(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        (s.pathcode_dir / "source").mkdir(parents=True)
        (s.pathcode_dir / "source" / "B55DEMO2.c").write_bytes(b"old body")
        s.saved["B55DEMO2"] = s.local["B55DEMO2"] = make_par("B55DEMO2", "BSFN", {"BUSFUNC/F1.xml": b"<x/>"})
        par = make_par("B55DEMO2", "BSFN", {"BUSFUNC/F1.xml": b"<x/>", "BUSFUNC/F2.xml": b"<x/>"}, srclng="C")
        res = run(ctx, "jde_omw_restore_par", project="PRJ100_01", object="B55DEMO2", type="BSFN",
                  files_b64={"B55DEMO2.c": {"b64": b64(b"new body"), "sha256": sha(b"new body")}},
                  **par_args(par))
        self.assertFalse(res["created"])
        self.assertEqual(res["loaded"]["BUSFUNC"], {"par": [2, 2], "loaded": [2, 2]})
        self.assertEqual((s.pathcode_dir / "source" / "B55DEMO2.c").read_bytes(), b"new body")
        tags = [Path(b).name for b in res["backups"]]
        self.assertTrue(tags[0].endswith("previous_save.par") and tags[1].endswith("before_restore.par"))
        self.assertTrue(tags[2].endswith("source_B55DEMO2.c.txt"), tags)
        self.assertNotIn("stage_specs", [c[0] for c in s.calls])


class VersionTests(unittest.TestCase):
    def test_version_create(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_version_create", project="PRJ100_01", object="R55DEMO1", version="demo0002",
                  from_version="DEMO0001", description="Demo version two")
        self.assertEqual(res["type"], "UBEVER")
        self.assertEqual(ctx.omw_session.calls[-1], ("ptiOMWAddObjectToProject",
                                                     ("PRJ100_01", "R55DEMO1|DEMO0002", "UBEVER", "E920")))
        res = run(ctx, "jde_omw_version_create", project="PRJ100_01N", object="P55DEMO1", version="DEMO0001",
                  from_version="P55DEMO1|ZJDE0001", description="Demo", no_po=True)
        self.assertEqual(res["type"], "APPLVER")
        self.assertTrue(ctx.omw_session.calls[-2][1][5])

    def test_version_create_refusals(self):
        ctx = make_ctx(self)
        for args, msg in [(dict(version="XJDE0009"), "reserved"),
                          (dict(project="PRJ100_01N"), "belong in PRJ100_01 "),
                          (dict(version="DEMO0001"), "already exists"),
                          (dict(from_version="NOPE"), "not found"),
                          (dict(object="R0006P"), "is not in the confirmed scope"),
                          (dict(po_template="bad name"), "po_template")]:
            a = dict(project="PRJ100_01", object="R55DEMO1", version="DEMO0005", from_version="DEMO0001",
                     description="x")
            a.update(args)
            with self.assertRaises(OpError, msg=str(args)) as cm:
                run(ctx, "jde_omw_version_create", **a)
            self.assertIn(msg.strip(), str(cm.exception))

    def test_version_specs(self):
        ctx = make_ctx(self)
        z = zip_bytes({"RDASPEC/R55DEMO1.DEMO0001.1.0.0.0.0.xml": b"<x/>",
                       "RDASPEC/R55DEMO1.DEMO0001.7.3.0.0.0.xml": b"<x/>"})
        res = run(ctx, "jde_omw_version_specs", project="PRJ100_01", object="R55DEMO1", version="DEMO0001",
                  specs_b64=b64(z), sha256=sha(z))
        self.assertEqual(res["replaced_keys"], [[1], [7, 3]])
        self.assertEqual(res["records"], 2)
        self.assertTrue(Path(res["backups"][0]).read_bytes().endswith(b"OLD!"))
        with self.assertRaisesRegex(OpError, "not a batch version"):
            other = zip_bytes({"RDASPEC/R55DEMO1.DEMO0002.1.0.0.0.0.xml": b"<x/>"})
            run(ctx, "jde_omw_version_specs", project="PRJ100_01", object="R55DEMO1", version="DEMO0002",
                specs_b64=b64(other), sha256=sha(other))
        with self.assertRaisesRegex(OpError, "only RDASPEC records"):
            run(ctx, "jde_omw_version_specs", project="PRJ100_01", object="R55DEMO1", version="DEMO0003",
                specs_b64=b64(z), sha256=sha(z))


class TableTests(unittest.TestCase):
    def test_generate_table(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_generate_table", project="PRJ100_01", table="F55DEMO1")
        self.assertTrue(res["generated"])
        self.assertIn("missing", res["note"])
        with self.assertRaisesRegex(OpError, "already exists in the database"):
            run(ctx, "jde_omw_generate_table", project="PRJ100_01", table="F55DEMO1")
        with self.assertRaisesRegex(OpError, "not a table \\(TBLE\\) of project"):
            run(ctx, "jde_omw_generate_table", project="PRJ100_01", table="F55DEMO2")
        with self.assertRaisesRegex(OpError, "custom tables"):
            run(ctx, "jde_omw_generate_table", project="PRJ100_01", table="V55DEMO1")


class UdoTests(unittest.TestCase):
    def test_dry_run_and_move(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        dry = run(ctx, "jde_omw_udo_move", project="PRJ100_01U", names=["DEMO_ORCH_ONE"], dry_run=True)
        self.assertEqual(dry["udos"][0]["plan"], ["add to PRJ100_01U", "remove from DEMO",
                                                 "RequestCheckOut into PRJ100_01U"])
        self.assertEqual(s.pti_names(), [])
        res = run(ctx, "jde_omw_udo_move", project="PRJ100_01U", names=["ORC_DEMO0001"])
        item = res["udos"][0]
        self.assertTrue(item["ok"])
        self.assertEqual(item["record"]["project"], "PRJ100_01U")
        self.assertEqual(s.pti_names(), ["ptiOMWAddObjectToProject", "ptiOMWRemoveObjectFromProject"])
        again = run(ctx, "jde_omw_udo_move", project="PRJ100_01U", names=["DEMO_ORCH_ONE"])
        self.assertEqual(again["udos"][0]["result"], "already in PRJ100_01U")

    def test_shared_udo_is_reserved(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_omw_udo_move", project="PRJ100_01U", names=["DEMO_ORCH_THREE"])
        self.assertTrue(res["udos"][0]["ok"])
        self.assertEqual(ctx.omw_session.calls[-1][1][0], "OID-0003")

    def test_refusals(self):
        ctx = make_ctx(self)
        for args, msg in [(dict(project="PRJ100_01"), "not a UDO project; UDOs go to PRJ100_01U"),
                          (dict(names=["DEMO_ORCH_TWO"]), "only Editing (02)"),
                          (dict(names=["DEMO_PAGE_X"]), "not a UDO type"),
                          (dict(names=["NOPE_UDO"]), "not found")]:
            a = dict(project="PRJ100_01U", names=["DEMO_ORCH_ONE"])
            a.update(args)
            with self.assertRaises(OpError, msg=str(args)) as cm:
                run(ctx, "jde_omw_udo_move", **a)
            self.assertIn(msg, str(cm.exception))
        narrow = make_ctx(self, scope_names=["R55DEMO*"])
        with self.assertRaisesRegex(OpError, "not in the confirmed scope"):
            run(narrow, "jde_omw_udo_move", project="PRJ100_01U", names=["DEMO_ORCH_ONE"])
        failing = make_ctx(self)
        failing.omw_session.udo_checkout_ok = False
        with self.assertRaisesRegex(OpError, "did not leave the token"):
            run(failing, "jde_omw_udo_move", project="PRJ100_01U", names=["DEMO_ORCH_ONE"])


class RealSessionTests(unittest.TestCase):
    def test_fake_backend_has_no_omw_session(self):
        ctx = make_ctx(self, fake=False)
        with self.assertRaisesRegex(OpError, "need the jdb backend"):
            run(ctx, "jde_omw_save", project="PRJ100_01", object="R55DEMO1", type="UBE")


if __name__ == "__main__":
    unittest.main()


class StandardVersionScope(unittest.TestCase):
    def test_version_of_standard_report_needs_exact_scope(self):
        import tempfile
        from pathlib import Path
        from jde_runner import guard, scope
        from jde_runner.context import Context, OpError
        from jde_runner.config import load_profile, load_policy
        import json
        tmp = Path(tempfile.mkdtemp())
        (tmp / "q.json").write_text(json.dumps({"mode": "build", "write_environments": ["DEMO920"],
                                                "project_patterns": ["PRJ*"]}))
        from tests.helpers import DEMO_PROFILE
        prof = load_profile(DEMO_PROFILE)
        ctx = Context(prof, load_policy(tmp / "q.json"), "t")
        object.__setattr__(prof, "work_dir", tmp) if False else None
        import dataclasses
        ctx.profile = dataclasses.replace(prof, work_dir=tmp)
        scope.save(tmp, {"projects": ["PRJ100_01"], "names": ["R0006P|DEMO0001", "R55DEMO*"]})
        self.assertEqual(guard.require_version(ctx, "R0006P", "DEMO0001"), "R0006P")
        with self.assertRaises(OpError):
            guard.require_version(ctx, "R0006P", "DEMO0002")
        self.assertEqual(guard.require_version(ctx, "R55DEMO1", "ANY0001"), "R55DEMO1")
