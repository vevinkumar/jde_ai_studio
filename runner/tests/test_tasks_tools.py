"""Task views: tree reads on the fake backend, task creation on the fake session."""
import unittest

from tests.test_omw_fakes import make_ctx, run

from jde_runner.context import OpError

MENU = {"view": "55", "parent": "G55DEMO",
        "tasks": [{"name": "G55DEMOT", "desc": "Demo test menu", "type": "folder", "hide_roles": ["DEMOROLE"],
                   "children": [{"name": "G55DEMOT10", "desc": "Work with demo", "type": "app", "app": "P55DEMO1",
                                 "form": "W55DEMO1A"},
                                {"name": "G55DEMOT20", "desc": "Demo report", "type": "report", "app": "R55DEMO1",
                                 "version": "DEMO0001", "prompt": "blind"}]}]}


class TreeTests(unittest.TestCase):
    def test_tree(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_task_tree", view="55")
        self.assertEqual((res["from_release"], res["thru_release"]), ("E900", "E999"))
        folder = res["tasks"][0]
        self.assertEqual((folder["name"], folder["seq"], folder["type"]), ("G55DEMO", 100, "07"))
        self.assertEqual([c["name"] for c in folder["children"]], ["G55DEMO10", "G55DEMO20"])
        self.assertEqual(folder["children"][0]["app"], "P55DEMO1")
        self.assertEqual(folder["children"][1]["hidden_for_roles"], 1)
        shallow = run(ctx, "jde_task_tree", view="55", depth=1)
        self.assertNotIn("children", shallow["tasks"][0])

    def test_tree_of_a_task_and_views(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_task_tree", task="G55DEMO")
        self.assertEqual(res["view"], "55")
        self.assertEqual(len(res["tasks"]), 2)
        views = run(ctx, "jde_task_tree")
        self.assertEqual(views["task_views"][0]["TASKNM"], "DEMO_VIEW")
        with self.assertRaisesRegex(OpError, "not found"):
            run(ctx, "jde_task_tree", task="NOPE")


class CreateTests(unittest.TestCase):
    def test_create(self):
        ctx = make_ctx(self)
        s = ctx.omw_session
        res = run(ctx, "jde_task_create", project="PRJ100_01V", definition=MENU)
        folder, app, rpt = res["tasks"]
        self.assertEqual((folder["parent"], folder["seq"]), ("T-FOLDER-1", 30))
        self.assertEqual((app["parent"], app["seq"], rpt["seq"]), (folder["taskid"], 10, 20))
        self.assertEqual(folder["omw"], [folder["taskid"], f"55|E900|E999|T-FOLDER-1|{folder['taskid']}|30",
                                         f"55|E900|E999|T-FOLDER-1|{folder['taskid']}|DEMOROLE"])
        inserts = [op for op in s.tables.log if op[0] == "insert"]
        self.assertEqual([op[1] for op in inserts], ["F9000", "F9001", "F9006", "F9000", "F9001", "F9000", "F9001"])
        f9000 = inserts[5][2]
        self.assertEqual((f9000["tasktype"], f9000["opcd"], f9000["ver"], f9000["pid"]), ("02", "1", "DEMO0001", "P9000"))
        adds = [c[1] for c in s.calls if c[0] == "ptiOMWAddObjectToProject"]
        self.assertEqual(len(adds), 7)
        self.assertTrue(all(a[0] == "PRJ100_01V" and a[3] == "E920" for a in adds))
        self.assertEqual({a[2] for a in adds}, {"SE_TASK", "SE_REL"})

    def test_dry_run_writes_nothing(self):
        ctx = make_ctx(self)
        res = run(ctx, "jde_task_create", project="PRJ100_01V", definition=dict(MENU, dry_run=True))
        self.assertTrue(res["dry_run"])
        self.assertEqual(ctx.omw_session.tables.log, [])
        self.assertEqual(ctx.omw_session.pti_names(), [])

    def test_refusals(self):
        ctx = make_ctx(self)
        for d, msg in [(dict(MENU, parent="NOPE"), "parent task NOPE not found"),
                       (dict(MENU, tasks=[dict(MENU["tasks"][0], name="G55DEMO10")]), "already exists"),
                       (dict(MENU, tasks=[dict(MENU["tasks"][0], hide_roles=["OTHER"])]), "no role variant"),
                       (dict(MENU, tasks=[{"name": "G55DEMOX", "desc": "x", "type": "app", "app": "R55DEMO1"}]),
                        "launches a P object"),
                       (dict(MENU, tasks=[{"name": "G55DEMOX", "desc": "x", "type": "report", "app": "R55DEMO1",
                                           "prompt": "values"}]), "needs a version"),
                       (dict(MENU, tasks=[{"name": "G55DEMOX", "desc": "x", "type": "app", "app": "P55DEMO1",
                                           "children": [{"name": "G55DEMOY", "desc": "y", "type": "folder"}]}]),
                        "only a folder"),
                       (dict(MENU, tasks=[{"name": "g55demox", "desc": "x", "type": "folder"}]), "upper case"),
                       (dict(MENU, tasks=[{"name": "G56OTHER", "desc": "x", "type": "folder"}]),
                        "not in the confirmed scope"),
                       (dict(MENU, view="5 5"), "view")]:
            with self.assertRaises(OpError, msg=str(d)) as cm:
                run(ctx, "jde_task_create", project="PRJ100_01V", definition=d)
            self.assertIn(msg, str(cm.exception))
        with self.assertRaisesRegex(OpError, "belong in PRJ100_01V"):
            run(ctx, "jde_task_create", project="PRJ100_01", definition=MENU)
        self.assertEqual(ctx.omw_session.tables.log, [])


if __name__ == "__main__":
    unittest.main()
