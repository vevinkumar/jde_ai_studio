"""HTTP API for cards and artifacts; scope confirmation through a real runner; store upgrade; jdekit lookup."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.fakes import RUNNER, FakeHub, ScriptedModel, calls, close_all, sha
from tests.helpers import ROOT
from tests.test_e2e import start_runner, start_studio
from jde_studio.store import Store


def http(base, app, method, path, body=None, raw=False):
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {app.token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            return (r.status, data, dict(r.headers)) if raw else (r.status, json.loads(data))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(pred, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


class CardAndArtifactApi(unittest.TestCase):
    def setUp(self):
        self.model = ScriptedModel([calls(("jde_ask_developer", {"instructions": "Generate F55DEMO1"}))])
        self.hub = FakeHub(handlers={})
        server, self.app, self.base = start_studio("writes", model=self.model, hub=self.hub)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.app.store._exec("INSERT INTO runners (id, name, secret, version, paired_at) VALUES (?, 'f', ?, '0', 0)",
                             (RUNNER, "00" * 32))
        _, conv = http(self.base, self.app, "POST", "/api/conversations", {"runner_id": RUNNER})
        self.cid = conv["id"]

    def conv(self):
        return http(self.base, self.app, "GET", f"/api/conversations/{self.cid}")[1]

    def test_answer_card_over_http(self):
        http(self.base, self.app, "POST", f"/api/conversations/{self.cid}/messages", {"text": "go"})
        card = wait(lambda: [c for c in self.conv()["cards"] if c["status"] == "pending"])[0]
        self.assertEqual(card["kind"], "action")
        self.assertEqual(card["payload"]["instructions"], "Generate F55DEMO1")
        path = f"/api/cards/{card['id']}"
        self.assertEqual(http(self.base, self.app, "POST", path, {"answer": "approve"})[0], 400)
        self.assertEqual(http(self.base, self.app, "POST", path, {"answer": "done", "note": 5})[0], 400)
        status, body = http(self.base, self.app, "POST", path, {"answer": "done", "note": " generated "})
        self.assertEqual((status, body["status"]), (200, "done"))
        self.assertEqual(http(self.base, self.app, "POST", path, {"answer": "failed"})[0], 409)
        data = wait(lambda: (lambda d: d if d["conversation"]["status"] == "idle" else None)(self.conv()))
        tool = [m for m in data["messages"] if m["role"] == "tool"][0]
        self.assertEqual(json.loads(tool["content"])["note"], "generated")
        self.assertEqual(http(self.base, self.app, "POST", "/api/cards/act_000000000000", {"answer": "done"})[0], 404)

    def test_artifacts_listed_and_downloaded(self):
        store = self.app.store
        art = store.add_artifact(self.cid, RUNNER, "ube_patch", "R55DEMO1", "UBE", b"PK-demo-par",
                                 files={"notes.txt": b"hello"}, summary=["one section added"],
                                 validation={"ok": True, "errors": [], "warnings": []},
                                 review={"describe": {"event_rules": "Do Section"}, "diff": "+ Do Section"})
        store.new_card(self.cid, "review", {"artifact_id": art, "object": "R55DEMO1"}, artifact_id=art)
        data = self.conv()
        self.assertEqual(data["artifacts"][0]["id"], art)
        self.assertNotIn("review", data["artifacts"][0])           # the list stays small
        self.assertEqual(data["cards"][0]["kind"], "review")
        status, detail = http(self.base, self.app, "GET", f"/api/artifacts/{art}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["review"]["diff"], "+ Do Section")
        self.assertEqual(detail["filename"], "R55DEMO1.par")
        self.assertEqual(detail["cards"][0]["kind"], "review")
        status, body, headers = http(self.base, self.app, "GET", f"/api/artifacts/{art}/download", raw=True)
        self.assertEqual((status, body), (200, b"PK-demo-par"))
        self.assertEqual(headers["X-Content-SHA256"], sha(b"PK-demo-par"))
        self.assertIn('filename="R55DEMO1.par"', headers["Content-Disposition"])
        status, body, _ = http(self.base, self.app, "GET", f"/api/artifacts/{art}/download?file=notes.txt", raw=True)
        self.assertEqual(body, b"hello")
        self.assertEqual(http(self.base, self.app, "GET", f"/api/artifacts/{art}/download?file=x")[0], 404)
        self.assertEqual(http(self.base, self.app, "GET", "/api/artifacts/art_000000000000")[0], 404)
        req = urllib.request.Request(self.base + f"/api/artifacts/{art}/download")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(e.exception.code, 401)

    def test_review_reject_over_http_reaches_the_model(self):
        store = self.app.store
        self.model.steps = []
        art = store.add_artifact(self.cid, RUNNER, "ube_patch", "R55DEMO1", "UBE", b"x")
        card = store.new_card(self.cid, "review", {"artifact_id": art, "object": "R55DEMO1"}, artifact_id=art)
        status, _ = http(self.base, self.app, "POST", f"/api/cards/{card}", {"answer": "reject", "note": "rename it"})
        self.assertEqual(status, 200)
        data = wait(lambda: (lambda d: d if d["conversation"]["status"] == "idle" and
                             len(d["messages"]) >= 2 else None)(self.conv()))
        self.assertIn("rename it", data["messages"][0]["text"])

    def test_page_renders_cards_without_inner_html(self):
        page = (ROOT / "studio" / "src" / "jde_studio" / "static" / "index.html").read_text()
        unsafe = re.search(r"\.(innerHTML|outerHTML)\s*\+?=|insertAdjacentHTML|document\.write|eval\(", page)
        self.assertIsNone(unsafe, unsafe and unsafe.group(0))
        for kind in ("approval", "scope", "action", "review"):
            self.assertIn(f'"{kind}"', page)


class ScopeThroughRealRunner(unittest.TestCase):
    def test_confirm_scope_writes_runner_scope(self):
        model = ScriptedModel([calls(("jde_confirm_scope", {"projects": ["PRJ100_01"], "names": ["R55DEMO*"],
                                                            "note": "demo report"}))])
        server, app, base = start_studio("writes", model=model)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        code = app.store.new_pairing_code()["code"]
        client, profile = start_runner(base, code, {"mode": "build", "project_patterns": ["PRJ*"],
                                                    "write_environments": ["DV920"]})
        self.addCleanup(client.stop)
        rid = json.loads((profile.work_dir / "link.json").read_text())["runner_id"]
        wait(lambda: rid in app.hub.online())
        names = [t["name"] for t in app.agent.tools(rid)[0]]
        self.assertIn("jde_confirm_scope", names)
        self.assertNotIn("jde_scope_set", names)
        _, conv = http(base, app, "POST", "/api/conversations", {"runner_id": rid})
        http(base, app, "POST", f"/api/conversations/{conv['id']}/messages", {"text": "work on R55DEMO1"})
        get = lambda: http(base, app, "GET", f"/api/conversations/{conv['id']}")[1]  # noqa: E731
        card = wait(lambda: [c for c in get()["cards"] if c["status"] == "pending"])[0]
        self.assertEqual(card["kind"], "scope")
        self.assertFalse((profile.work_dir / "scope.json").exists())
        http(base, app, "POST", f"/api/cards/{card['id']}", {"answer": "confirm"})
        data = wait(lambda: (lambda d: d if d["conversation"]["status"] == "idle" else None)(get()))
        tool = [m for m in data["messages"] if m["role"] == "tool"][0]
        self.assertFalse(tool["is_error"], tool)
        scope = json.loads((profile.work_dir / "scope.json").read_text())
        self.assertEqual((scope["projects"], scope["names"]), (["PRJ100_01"], ["R55DEMO*"]))
        self.assertEqual(scope["note"], "demo report")


class StoreUpgrade(unittest.TestCase):
    def test_old_approvals_move_into_cards(self):
        path = Path(tempfile.mkdtemp()) / "studio.db"
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE approvals (id TEXT PRIMARY KEY, conversation_id TEXT, call_id TEXT, "
                         "tool TEXT, args TEXT, status TEXT, created_at REAL, decided_at REAL);"
                         "INSERT INTO approvals VALUES ('apr_0123456789ab', 'cnv_1', 'c1', 'jde_omw_save', "
                         "'{\"project\": \"PRJ100_01\"}', 'approved', 1, 2);")
        db.commit()
        db.close()
        store = Store(path)
        self.addCleanup(store.close)
        self.assertEqual(store.approvals("cnv_1")[0]["args"], {"project": "PRJ100_01"})
        self.assertEqual(store.card("apr_0123456789ab")["kind"], "approval")
        self.assertFalse(store._exec("SELECT name FROM sqlite_master WHERE name = 'approvals'"))
        Store(path).close()                                  # opening again is harmless

    def test_restart_expires_blocking_cards_only(self):
        store = Store(Path(tempfile.mkdtemp()) / "studio.db")
        self.addCleanup(store.close)
        cid = store.new_conversation(RUNNER, "t")
        a = store.new_card(cid, "action", {"instructions": "x"})
        r = store.new_card(cid, "review", {"artifact_id": "art_x"})
        store.reset_interrupted()
        self.assertEqual(store.card(a)["status"], "expired")
        self.assertEqual(store.card(r)["status"], "pending")
        self.assertIsNone(store.answer_card(a, "done"))
        self.assertEqual(store.answer_card(r, "accept", "fine")["status"], "accepted")


class JdekitLookup(unittest.TestCase):
    def run_python(self, code: str, extra_env: dict | None = None) -> str:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "JDEKIT_PATH")}
        env["PYTHONPATH"] = str(ROOT / "studio" / "src")
        env.update(extra_env or {})
        out = subprocess.run([sys.executable, "-c", code], env=env, cwd=tempfile.mkdtemp(), capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_repository_layout(self):
        code = ("import importlib.util, sys\n"
                "before = importlib.util.find_spec('jdekit') is not None\n"
                "from jde_studio import kit\n"
                "import jdekit\n"
                "print(before, kit.api().__name__, jdekit.__file__)")
        before, name, path = self.run_python(code).split(" ", 2)
        if before == "True":
            self.skipTest("jdekit is installed in this Python")
        self.assertEqual(name, "jdekit.api")
        self.assertTrue(Path(path).resolve().is_relative_to((ROOT / "jdekit" / "src").resolve()))

    def test_environment_variable(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "jdekit").mkdir()
        (folder / "jdekit" / "__init__.py").write_text("MARK = 'env'\n")
        code = ("import importlib.util\n"
                "if importlib.util.find_spec('jdekit') is not None: print('installed'); raise SystemExit\n"
                "from jde_studio import kit\n"
                "import jdekit\n"
                "print(jdekit.MARK)\n"
                "try:\n    kit.orch()\nexcept kit.KitUnavailable as e:\n    print('unavailable')")
        out = self.run_python(code, {"JDEKIT_PATH": str(folder)}).splitlines()
        if out[0] == "installed":
            self.skipTest("jdekit is installed in this Python")
        self.assertEqual(out, ["env", "unavailable"])


def tearDownModule():
    close_all()


if __name__ == "__main__":
    unittest.main()
