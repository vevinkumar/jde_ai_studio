import unittest
from unittest import mock

from tests.helpers import ROOT  # noqa: F401
from jde_studio import models
from jde_studio.config import ModelSettings

TOOLS = [{"name": "jde_query", "description": "read rows", "inputSchema": {"type": "object"}}]
HISTORY = [
    {"role": "user", "text": "rows of F0010"},
    {"role": "assistant", "text": "Reading.", "tool_calls": [{"id": "c1", "name": "jde_query", "args": {"table": "F0010"}}]},
    {"role": "tool", "call_id": "c1", "name": "jde_query", "content": "{\"rows\": []}", "is_error": False},
]


class ModelTests(unittest.TestCase):
    def test_anthropic_shape(self):
        seen = {}

        def fake(url, headers, body, timeout):
            seen.update(url=url, headers=headers, body=body)
            return {"content": [{"type": "text", "text": "Done."},
                                {"type": "tool_use", "id": "c2", "name": "jde_query", "input": {"table": "F0006"}}]}

        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch.object(models, "_post", fake):
            m = models.AnthropicModel(ModelSettings("anthropic", model="m1"))
            r = m.complete("sys", HISTORY, TOOLS)
        self.assertTrue(seen["url"].endswith("/v1/messages"))
        self.assertEqual(seen["headers"]["x-api-key"], "k")
        msgs = seen["body"]["messages"]
        self.assertEqual(msgs[1]["content"][1]["type"], "tool_use")
        self.assertEqual(msgs[2]["content"][0]["type"], "tool_result")
        self.assertEqual(seen["body"]["tools"][0]["input_schema"], {"type": "object"})
        self.assertEqual(r["tool_calls"][0]["args"], {"table": "F0006"})
        self.assertEqual(r["text"], "Done.")

    def test_openai_shape(self):
        seen = {}

        def fake(url, headers, body, timeout):
            seen.update(url=url, headers=headers, body=body)
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "jde_query", "arguments": "{\"table\":\"F0006\"}"}}]}}]}

        with mock.patch.dict("os.environ", {"GW_KEY": "k"}), mock.patch.object(models, "_post", fake):
            m = models.OpenAIModel(ModelSettings("openai", model="m1", base_url="https://gw.example/v1",
                                                 api_key_env="GW_KEY"))
            r = m.complete("sys", HISTORY, TOOLS)
        self.assertEqual(seen["url"], "https://gw.example/v1/chat/completions")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer k")
        msgs = seen["body"]["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[2]["tool_calls"][0]["function"]["arguments"], "{\"table\": \"F0010\"}")
        self.assertEqual(msgs[3], {"role": "tool", "tool_call_id": "c1", "content": "{\"rows\": []}"})
        self.assertEqual(r["tool_calls"][0]["name"], "jde_query")

    def test_missing_key(self):
        from jde_studio.config import SettingsError
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(SettingsError):
            models.AnthropicModel(ModelSettings("anthropic", model="m1"))

    def test_mock(self):
        m = models.MockModel(ModelSettings("mock"))
        r = m.complete("s", [{"role": "user", "text": "show f0010"}],
                       [{"name": "jde_probe"}, {"name": "jde_query"}])
        self.assertEqual([c["name"] for c in r["tool_calls"]], ["jde_probe", "jde_query"])
        done = m.complete("s", HISTORY, TOOLS)
        self.assertIn("jde_query: ok", done["text"])


if __name__ == "__main__":
    unittest.main()
