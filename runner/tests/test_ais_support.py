"""A fake AIS server on localhost for the AIS tests (no test cases in this module)."""
from __future__ import annotations

import base64
import html
import io
import json
import re
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.helpers import DEMO_PROFILE

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PASSWORD = "demo-password"


def fixture(name: str):
    return json.loads((FIXTURES / f"ais_{name}.json").read_text(encoding="utf-8"))


class FakeAis:
    """State and behaviour of the fake server; tests change the attributes to steer it."""

    def __init__(self):
        self.config = fixture("defaultconfig")
        self.login_env = "JDV920"
        self.form_response = fixture("form_w01012b")
        self.upload_list = fixture("studio_upload")["fileList"]
        self.run_response = fixture("orch_run")
        self.drop_groovy = False        # store the Studio's default script instead of the uploaded one
        self.renumber = True            # give new objects the Studio's own OMW names
        self.calls: list = []           # (method, path, body)
        self.tokens: set = set()
        self.uploaded: dict = {}        # entry -> xml text of the last upload
        self.saved: list = []
        self.store: dict = {}           # (kind, omw) -> (name, xml text)
        self.listing: dict = {}         # kind -> [{name, omwObjectName, group}]

    def paths(self):
        return [p for _, p, _ in self.calls]

    def body_of(self, path_part: str):
        return [b for _, p, b in self.calls if path_part in p]

    # -- request handling ------------------------------------------------------------------------------------------
    def handle(self, method: str, path: str, headers, body):
        self.calls.append((method, path, body))
        if path == "/jderest/defaultconfig" and method == "GET":
            return 200, self.config
        if path in ("/jderest/v2/tokenrequest", "/jderest/studio/login"):
            if body.get("username") != "DEMO" or body.get("password") != PASSWORD:
                return 403, {"message": "Authorization Failure", "exception": "AISException"}
            res = fixture("login")
            res["environment"] = body.get("environment") or self.login_env
            token = f"TOKEN-{len(self.tokens) + 1}"
            res["userInfo"]["token"] = token
            self.tokens.add(token)
            return 200, res
        if path in ("/jderest/v2/tokenrequest/logout", "/jderest/studio/logout"):
            self.tokens.discard(body.get("token"))
            return 200, {"status": "Success"}
        token = body.get("token") if path == "/jderest/v2/formservice" else headers.get("jde-AIS-Auth")
        if token not in self.tokens:
            return 444, {"message": "Invalid token", "exception": "AISException"}
        if path == "/jderest/v2/formservice":
            return 200, self.form_response
        m = re.fullmatch(r"/jderest/studio/importexport/uploadFile/([^/]+)/([a-z0-9]+)/"
                         r"application-x-zip-compressed/true/1", path)
        if m:
            data = base64.b64decode(body["metaData"])
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                self.uploaded = {n: z.read(n).decode("utf-8") for n in z.namelist() if not n.endswith("/")}
            return 200, {"fileList": self.upload_list}
        if path.startswith("/jderest/studio/importexport/saveUploadedFile/"):
            selection = json.loads(body["metaData"])
            self.saved.append(selection)
            for n, f in enumerate(selection, 1):
                entry = next(e for e in self.uploaded if e.endswith("/" + f["fileName"]))
                self._store(entry, n)
            return 200, {"fileList": [{"fileName": f["fileName"], "message": "success"} for f in selection]}
        m = re.fullmatch(r"/jderest/studio/udo/getList/(ORCH|SREQ|RULE)", path)
        if m:
            return 200, self.listing.get(m.group(1), [])
        m = re.fullmatch(r"/jderest/studio/udo/getSingle/(ORCH|SREQ|RULE)/(\w+)", path)
        if m:
            item = self.store.get((m.group(1), m.group(2)))
            if item is None:
                return 500, {"message": f"{m.group(2)} not found", "exception": "AISException"}
            scripts = [html.unescape(g) for g in re.findall(r"<groovyMethod>(.*?)</groovyMethod>", item[1], re.S)]
            return 200, {"omwObjectName": m.group(2), "name": item[0],
                         "metaData": json.dumps({"name": item[0], "groovy": scripts})}
        m = re.fullmatch(r"/jderest/studio/client/orchestrator/(\w+)", path)
        if m:
            return 200, dict(self.run_response, received=body)
        return 404, {"message": f"no service {path}"}

    def _store(self, entry: str, n: int):
        text = self.uploaded[entry]
        kind = {"Orchestrations": "ORCH", "ServiceRequests": "SREQ", "Rules": "RULE"}[entry.split("/")[0]]
        name = re.search(r"<name>(\w+)</name>", text).group(1)
        omw = re.search(r"<omwObjectName>(\w+)</omwObjectName>", text).group(1)
        if self.renumber:
            omw = f"{omw[:3]}_26120100{n:02d}CUST"
        if self.drop_groovy:
            text = re.sub(r"<groovyMethod>.*?</groovyMethod>", "<groovyMethod>// Add logic here</groovyMethod>",
                          text, flags=re.S)
        self.store[(kind, omw)] = (name, text)
        self.listing.setdefault(kind, []).append({"name": name, "omwObjectName": omw, "group": "Personal"})


class _Handler(BaseHTTPRequestHandler):
    fake: FakeAis = None

    def log_message(self, *args):
        pass

    def _serve(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = json.loads(raw) if raw else {}
        status, res = self.fake.handle(method, self.path, self.headers, body)
        data = json.dumps(res).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")


class FakeServer:
    def __init__(self):
        self.fake = FakeAis()
        handler = type("Handler", (_Handler,), {"fake": self.fake})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def write_config(url: str, mode: str = "build", write_envs=("DV920",), ais_extra=None):
    """Temporary profile and policy files for the fake backend with an ais section -> (profile, policy, tmp dir)."""
    tmp = Path(tempfile.mkdtemp())
    profile = json.loads(DEMO_PROFILE.read_text())
    profile["fake_fixture"] = str((DEMO_PROFILE.parent / profile["fake_fixture"]).resolve())
    profile["runner"]["work_dir"] = str(tmp / "work")
    profile["ais"] = {"url": url, "user": "demo", "role": "*ALL", "timeout_seconds": 10, "proxy": "none",
                      **(ais_extra or {})}
    (tmp / "p.json").write_text(json.dumps(profile))
    (tmp / "q.json").write_text(json.dumps({"mode": mode, "allowed_datasources": ["*"],
                                            "write_environments": list(write_envs), "project_patterns": ["PRJ100*"]}))
    return tmp / "p.json", tmp / "q.json", tmp
