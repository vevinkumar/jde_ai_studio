import ctypes
import json
import unittest
from types import SimpleNamespace

from tests import helpers  # noqa: F401  (puts runner/src on the path)
from tests.test_ais_support import PASSWORD, FakeServer

from jde_runner.ais import AisClient, AisError, AisSettings, StudioClient, writable
from jde_runner.ais import credentials, udo_zip
from jde_runner.ais.studio import plan


def profile(**ais):
    return SimpleNamespace(section=lambda name: ais if name == "ais" else {})


class SettingsTests(unittest.TestCase):
    def test_from_profile(self):
        s = AisSettings.from_profile(profile(url="https://ais.example.test:9300/", user="demo", environment="jdv920"))
        self.assertEqual((s.url, s.user, s.environment, s.role, s.timeout_seconds),
                         ("https://ais.example.test:9300", "DEMO", "JDV920", "*ALL", 120))
        self.assertFalse(s.insecure)

    def test_refusals(self):
        for sec, text in (({"user": "DEMO"}, "ais.url"), ({"url": "https://h"}, "ais.user"),
                          ({"url": "ftp://h", "user": "D"}, "https://"),
                          ({"url": "https://h/jderest", "user": "D"}, "without a path"),
                          ({"url": "http://ais.example.test", "user": "D"}, "allow_http"),
                          ({"url": "https://h", "user": "D", "timeout_seconds": 0}, "timeout_seconds")):
            with self.assertRaises(AisError) as cm:
                AisSettings.from_profile(profile(**sec))
            self.assertIn(text, str(cm.exception))

    def test_http_allowed(self):
        self.assertTrue(AisSettings.from_profile(profile(url="http://localhost:9300", user="D")).insecure)
        AisSettings.from_profile(profile(url="http://ais.example.test", user="D", allow_http=True))

    def test_writable(self):
        self.assertTrue(writable("JDV920", ["DV920"]))
        self.assertTrue(writable("dv920", ["DV920"]))
        self.assertFalse(writable("JPD920", ["DV920"]))
        self.assertFalse(writable("", ["DV920"]))
        self.assertFalse(writable("JDV920", []))


class FakeAdvapi:
    """CredWriteW / CredReadW / CredFree over a dict, reading and writing the real CREDENTIALW structure."""

    def __init__(self):
        self.items = {}
        self.error = 0
        self.freed = 0
        self._keep = []

    def CredWriteW(self, pcred, flags):
        c = pcred._obj
        self.items[c.TargetName] = {"type": c.Type, "comment": c.Comment, "user": c.UserName, "persist": c.Persist,
                                    "blob": ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)}
        return 1

    def CredReadW(self, target, typ, flags, pp):
        item = self.items.get(target)
        if item is None or typ != credentials.CRED_TYPE_GENERIC:
            self.error = credentials.ERROR_NOT_FOUND
            return 0
        blob = (ctypes.c_ubyte * len(item["blob"])).from_buffer_copy(item["blob"])
        cred = credentials.CREDENTIALW(Type=item["type"], TargetName=target, Comment=item["comment"],
                                       CredentialBlobSize=len(item["blob"]),
                                       CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)),
                                       UserName=item["user"])
        self._keep += [blob, cred]
        pp._obj.contents = cred
        return 1

    def CredFree(self, p):
        self.freed += 1

    def last_error(self):
        return self.error


class CredentialTests(unittest.TestCase):
    def test_windows_store_round_trip(self):
        api = FakeAdvapi()
        store = credentials.WindowsCredentialStore(api)
        target = store.write("https://AIS.example.test:9300/", "demo", "pässwörd")
        self.assertEqual(target, "JDE AI Studio/AIS/DEMO@https://ais.example.test:9300")
        item = api.items[target]
        self.assertEqual((item["type"], item["persist"], item["comment"], item["user"]),
                         (1, 2, "https://ais.example.test:9300", "DEMO"))
        self.assertEqual(item["blob"], "pässwörd".encode("utf-16-le"))
        self.assertEqual(store.read("https://ais.example.test:9300", "DEMO"), "pässwörd")
        self.assertEqual(api.freed, 1)
        # bound to the URL and user it was saved for
        self.assertIsNone(store.read("https://other.example.test:9300", "DEMO"))
        self.assertIsNone(store.read("https://ais.example.test:9300", "OTHER"))
        api.items[target]["comment"] = "https://changed.example.test"
        self.assertIsNone(store.read("https://ais.example.test:9300", "DEMO"))

    def test_errors(self):
        api = FakeAdvapi()
        store = credentials.WindowsCredentialStore(api)
        with self.assertRaises(credentials.CredentialError):
            store.write("https://h", "D", "")
        with self.assertRaises(credentials.CredentialError):
            store.write("https://h", "D", "x" * 2000)
        api.CredReadW = lambda *a: 0
        api.error = 5
        with self.assertRaises(credentials.CredentialError):
            store.read("https://h", "D")

    def test_not_windows(self):
        import os
        if os.name == "nt":
            self.skipTest("Windows")
        with self.assertRaises(credentials.CredentialError):
            credentials.WindowsCredentialStore().read("https://h", "D")

    def test_memory_store(self):
        m = credentials.MemoryCredentialStore()
        m.write("https://h/", "demo", "pw")
        self.assertEqual(m.read("https://H", "DEMO"), "pw")


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = FakeServer()
        cls.settings = AisSettings(url=cls.server.url, user="DEMO", timeout_seconds=10, use_system_proxy=False)

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def setUp(self):
        self.server.fake.calls.clear()

    def test_config_login_form_logout(self):
        c = AisClient(self.settings, PASSWORD)
        self.assertEqual(c.config()["defaultEnvironment"], "JDV920")
        info = c.login()
        self.assertEqual(info, {"user": "DEMO", "environment": "JDV920", "role": "*ALL", "address_number": "4242"})
        login = self.server.fake.body_of("/jderest/v2/tokenrequest")[0]
        self.assertEqual(login["deviceName"], "JDE-AI-Studio-Runner")
        self.assertNotIn("environment", login)
        res = c.form_request({"formName": "P01012_W01012B"})
        self.assertIn("fs_P01012_W01012B", res)
        sent = self.server.fake.body_of("/jderest/v2/formservice")[0]
        self.assertEqual(sent["token"], c.token)
        c.logout()
        self.assertIsNone(c.token)
        self.assertEqual(self.server.fake.paths()[-1], "/jderest/v2/tokenrequest/logout")
        self.assertEqual(self.server.fake.tokens, set())

    def test_bad_password(self):
        with self.assertRaises(AisError) as cm:
            AisClient(self.settings, "wrong").login()
        self.assertIn("HTTP 403: Authorization Failure", str(cm.exception))
        with self.assertRaises(AisError):
            AisClient(self.settings, "").login()

    def test_unreachable(self):
        s = AisSettings(url="http://127.0.0.1:9", user="DEMO", timeout_seconds=5, use_system_proxy=False)
        with self.assertRaises(AisError):
            AisClient(s, PASSWORD).config()

    def test_context_manager_logs_out(self):
        with StudioClient(self.settings, PASSWORD) as c:
            c.login()
            self.assertEqual(len(self.server.fake.tokens), 1)
        self.assertEqual(self.server.fake.tokens, set())

    def test_studio_headers(self):
        seen = []

        class Transport:
            def request(self, method, url, headers, body, timeout):
                seen.append((url, dict(headers), json.loads(body) if body else None))
                if url.endswith("/login"):
                    return 200, json.dumps({"environment": "JDV920", "username": "DEMO",
                                            "userInfo": {"token": "T1", "addressNumber": 7}})
                return 200, json.dumps({"jde__status": "SUCCESS", "Out": "1"})

        c = StudioClient(self.settings, PASSWORD, Transport())
        c.environment = "JDV920"
        c.login()
        self.assertEqual(seen[0][1]["jde-AIS-Auth-Device"], "JDE__Studio")
        self.assertEqual(seen[0][2], {"environment": "JDV920", "role": "*ALL", "username": "DEMO",
                                      "password": PASSWORD})
        status, res, err = c.run("DEMO_ORCH_X", {"In": "1"})
        self.assertEqual((status, res["Out"], err), ("SUCCESS", "1", ""))
        url, headers, body = seen[-1]
        self.assertTrue(url.endswith("/jderest/studio/client/orchestrator/DEMO_ORCH_X"))
        self.assertEqual((headers["jde-AIS-Auth"], headers["jde-User-Name"]), ("T1", "DEMO"))
        self.assertEqual(body, {"In": "1"})

    def test_service_exception(self):
        class Transport:
            def request(self, *a):
                return 200, json.dumps({"exception": "AISException", "message": "form not found"})
        with self.assertRaises(AisError) as cm:
            AisClient(self.settings, PASSWORD, Transport()).config()
        self.assertIn("form not found", str(cm.exception))

        class NotJson:
            def request(self, *a):
                return 200, "<html>"
        with self.assertRaises(AisError):
            AisClient(self.settings, PASSWORD, NotJson()).config()


class PlanTests(unittest.TestCase):
    def test_plan(self):
        from tests.test_ais_support import fixture
        files = fixture("studio_upload")["fileList"] + [{"fileName": "X.xml", "message": "no_update_allowed"},
                                                       {"fileName": "Y.xml", "message": "strange"}]
        sel, skip = plan(files, overwrite=False)
        self.assertEqual([f["fileName"] for f in sel],
                         ["DEMO_ORCH_GetAddressNames.xml", "DEMO_GRVY_ShapeAddressNames.xml"])
        self.assertTrue(all(f["message"] == "ready_to_submit" and f["uploadFile"] for f in sel))
        reasons = {f["fileName"]: r for f, r in skip}
        self.assertIn("overwrite", reasons["DEMO_DREQ_AddressNames.xml"])
        self.assertIn("shared", reasons["DEMO_GRVY_PrepAddressNames.xml"])
        self.assertIn("no update allowed", reasons["X.xml"])
        self.assertIn("not importable", reasons["Y.xml"])
        sel, skip = plan(files, overwrite=True)
        self.assertEqual(len(sel), 3)


class UdoZipTests(unittest.TestCase):
    def test_read_and_refusals(self):
        from tests.test_ais_tools import demo_zip, make_zip
        info = udo_zip.read(demo_zip())
        self.assertEqual(info["orchestrations"], ["DEMO_ORCH_GetAddressNames"])
        self.assertEqual(len(info["objects"]), 4)
        self.assertEqual(list(info["scripts"]), ["demo_grvy_shapeaddressnames.xml", "demo_grvy_prepaddressnames.xml"])
        for files, text in (({"README.txt": "x"}, "unexpected entry"),
                            ({"Other/": ""}, "unexpected folder"),
                            ({"Orchestrations/a.xml": "<Foo><name>A</name></Foo>"}, "root <Foo>"),
                            ({"Orchestrations/a.xml": "<Orchestration><name>bad name</name></Orchestration>"},
                             "UDO name"),
                            ({"Orchestrations/a.xml": "<!DOCTYPE x><Orchestration/>"}, "document type"),
                            ({"Orchestrations/a.xml": "<Orchestration>"}, "well-formed"),
                            ({"Orchestrations/": ""}, "holds no")):
            with self.assertRaises(udo_zip.UdoZipError) as cm:
                udo_zip.read(make_zip(files))
            self.assertIn(text, str(cm.exception))
        with self.assertRaises(udo_zip.UdoZipError):
            udo_zip.read(b"nope")

    def test_fingerprint(self):
        script = "import x;\n// a comment that is long enough to count\nString s = 'a long enough line of code here';\n"
        self.assertEqual(udo_zip.fingerprint(script), "String s = 'a long enough line of code here';")
        self.assertEqual(udo_zip.fingerprint("short"), "")
        self.assertTrue(udo_zip.contains({"a": [{"b": "xx needle yy"}]}, "needle"))
        self.assertFalse(udo_zip.contains({"a": 1}, "needle"))


if __name__ == "__main__":
    unittest.main()
