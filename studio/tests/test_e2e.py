"""Studio and runner together: pairing, the outbound link, signed commands, the agent loop and approvals."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from tests.helpers import DEMO_PROFILE
from jde_studio.config import ModelSettings, Settings
from jde_studio.web import build


def start_studio(approval: str, model=None, hub=None):
    data = Path(tempfile.mkdtemp())
    settings = Settings(host="127.0.0.1", port=0, public_url=None, data_dir=data, approval=approval,
                        model=ModelSettings("mock"))
    server, app = build(settings, model=model, hub=hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, app, f"http://127.0.0.1:{server.server_address[1]}"


def start_runner(studio_url: str, code: str, policy: dict | None = None):
    from jde_runner.audit import Audit
    from jde_runner.config import load_policy, load_profile
    from jde_runner.jobs import JobManager
    from jde_runner.link.client import LinkClient, load_credentials, pair
    from jde_runner.mcp.server import Server
    tmp = Path(tempfile.mkdtemp())
    prof = json.loads(DEMO_PROFILE.read_text())
    prof["fake_fixture"] = str((DEMO_PROFILE.parent / prof["fake_fixture"]).resolve())
    prof["runner"]["work_dir"] = str(tmp / "work")
    (tmp / "p.json").write_text(json.dumps(prof))
    (tmp / "q.json").write_text(json.dumps(policy or {"mode": "read"}))
    profile, policy = load_profile(tmp / "p.json"), load_policy(tmp / "q.json")
    pair(profile, studio_url, code)
    audit = Audit(profile.work_dir / "audit.jsonl", profile.name)
    server = Server(profile, policy, JobManager(profile.source, policy.source, profile.work_dir, 60), audit, include_studio=True)
    client = LinkClient(profile, server, audit, load_credentials(profile))
    threading.Thread(target=client.run_forever, daemon=True).start()
    return client, profile


class E2E(unittest.TestCase):
    def call(self, base, app, method, path, body=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {app.token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, pred, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            v = pred()
            if v:
                return v
            time.sleep(0.2)
        self.fail("timed out")

    def setup_pair(self, approval):
        server, app, base = start_studio(approval)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        code = app.store.new_pairing_code()["code"]
        client, profile = start_runner(base, code)
        self.addCleanup(client.stop)
        rid = json.loads((profile.work_dir / "link.json").read_text())["runner_id"]
        self.wait(lambda: rid in app.hub.online())
        return app, base, rid, profile

    def test_conversation_through_runner(self):
        app, base, rid, profile = self.setup_pair("writes")
        status, state = self.call(base, app, "GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(state["runners"][0]["online"])
        _, conv = self.call(base, app, "POST", "/api/conversations", {"runner_id": rid})
        status, _ = self.call(base, app, "POST", f"/api/conversations/{conv['id']}/messages",
                              {"text": "Show me F0010"})
        self.assertEqual(status, 202)
        data = self.wait(lambda: (lambda d: d if d["conversation"]["status"] == "idle" else None)(
            self.call(base, app, "GET", f"/api/conversations/{conv['id']}")[1]))
        tools = [m for m in data["messages"] if m["role"] == "tool"]
        self.assertEqual([t["name"] for t in tools], ["jde_probe", "jde_query"])
        self.assertFalse(any(t["is_error"] for t in tools), tools)
        self.assertIn("Demo Company", tools[1]["content"])
        self.assertIn("Mock model summary", data["messages"][-1]["text"])
        audit = (profile.work_dir / "audit.jsonl").read_text()
        self.assertIn("link_command", audit)
        rows = app.store._exec("SELECT status FROM commands")
        self.assertEqual({r["status"] for r in rows}, {"done"})

    def test_approval_flow_and_refusals(self):
        app, base, rid, _ = self.setup_pair("all")
        _, conv = self.call(base, app, "POST", "/api/conversations", {"runner_id": rid})
        self.call(base, app, "POST", f"/api/conversations/{conv['id']}/messages", {"text": "check the runner"})
        pending = self.wait(lambda: [a for a in self.call(base, app, "GET", f"/api/conversations/{conv['id']}")[1]
                                     ["approvals"] if a["status"] == "pending"])
        status, _ = self.call(base, app, "POST", f"/api/conversations/{conv['id']}/messages", {"text": "again"})
        self.assertEqual(status, 409)
        self.call(base, app, "POST", f"/api/approvals/{pending[0]['id']}", {"approve": False})
        data = self.wait(lambda: (lambda d: d if d["conversation"]["status"] == "idle" else None)(
            self.call(base, app, "GET", f"/api/conversations/{conv['id']}")[1]))
        tool = [m for m in data["messages"] if m["role"] == "tool"][0]
        self.assertTrue(tool["is_error"])
        self.assertIn("declined", tool["content"])
        self.assertEqual(self.call(base, app, "POST", f"/api/approvals/{pending[0]['id']}", {"approve": True})[0], 409)

    def test_auth_and_pairing_codes(self):
        server, app, base = start_studio("writes")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        req = urllib.request.Request(base + "/api/state")
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(e.exception.code, 401)
        code = app.store.new_pairing_code()["code"]
        body = json.dumps({"code": code, "name": "x"}).encode()
        ok = urllib.request.urlopen(urllib.request.Request(base + "/api/pair", data=body, method="POST"), timeout=10)
        self.assertEqual(ok.status, 201)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/pair", data=body, method="POST"), timeout=10)
        self.assertEqual(e.exception.code, 403)

    def test_runner_refuses_forged_command(self):
        app, base, rid, profile = self.setup_pair("writes")
        conn = app.hub._conns[rid]
        real = conn.secret
        conn.secret = "00" * 32          # the Studio signs with the wrong key
        try:
            res = app.hub.call(rid, "jde_probe", {}, timeout=30)
        finally:
            conn.secret = real
        self.assertTrue(res is None or res.get("isError"))
        self.assertIn("link_refused", (profile.work_dir / "audit.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
