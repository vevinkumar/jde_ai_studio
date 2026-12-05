"""Model adapters behind one interface. Messages use a neutral form:

  {"role": "user", "text": "..."}
  {"role": "assistant", "text": "...", "tool_calls": [{"id": "...", "name": "...", "args": {...}}]}
  {"role": "tool", "call_id": "...", "name": "...", "content": "...", "is_error": false}

complete() returns {"text": "...", "tool_calls": [...]}.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .config import ModelSettings


class ModelError(Exception):
    pass


THINK = re.compile(r"<think>.*?(</think>|$)", re.S | re.I)


def visible(text: str) -> str:
    """Drop a reasoning model's <think> ... </think> block from the answer."""
    return THINK.sub("", text or "").strip()


def _post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise ModelError(f"model API returned {e.code}: {detail}") from None
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise ModelError(f"model API call failed: {e}") from None


class AnthropicModel:
    """Anthropic Messages API."""

    def __init__(self, s: ModelSettings):
        self.s, self.key = s, s.api_key()
        self.url = (s.base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                blocks = [{"type": "text", "text": m["text"]}] if m.get("text") else []
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                           for c in m.get("tool_calls", [])]
                out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no reply)"}]})
            elif m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["call_id"], "content": m["content"],
                         "is_error": bool(m.get("is_error"))}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        body = {"model": self.s.model, "max_tokens": self.s.max_tokens, "system": system, "messages": out,
                "tools": [{"name": t["name"], "description": t.get("description", ""),
                           "input_schema": t.get("inputSchema", {"type": "object"})} for t in tools]}
        r = _post(self.url, {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, body, self.s.timeout_seconds)
        text = visible("".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text"))
        calls = [{"id": b["id"], "name": b["name"], "args": b.get("input") or {}}
                 for b in r.get("content", []) if b.get("type") == "tool_use"]
        return {"text": text, "tool_calls": calls}


class OpenAIModel:
    """OpenAI-compatible Chat Completions API (also served by many other providers and gateways)."""

    def __init__(self, s: ModelSettings):
        self.s, self.key = s, s.api_key()
        self.url = (s.base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        out: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                msg = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                         for c in m["tool_calls"]]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["call_id"], "content": m["content"]})
        body = {"model": self.s.model, "messages": out,
                "tools": [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                            "parameters": t.get("inputSchema", {"type": "object"})}}
                          for t in tools]}
        r = _post(self.url, {"Authorization": f"Bearer {self.key}"}, body, self.s.timeout_seconds)
        try:
            msg = r["choices"][0]["message"]
        except (KeyError, IndexError):
            raise ModelError(f"unexpected model response: {str(r)[:300]}") from None
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": c["id"], "name": c["function"]["name"], "args": args})
        return {"text": visible(msg.get("content") or ""), "tool_calls": calls}


class MockModel:
    """Fixed behaviour for trying the Studio without an API key: checks the runner, reads the table you name,
    then summarises the tool results."""

    def __init__(self, s: ModelSettings):
        self.n = 0

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        names = {t["name"] for t in tools}
        last = messages[-1] if messages else {"role": "user", "text": ""}
        if last["role"] == "user":
            calls = []
            if "jde_probe" in names:
                calls.append(self._call("jde_probe", {}))
            table = re.search(r"\b(F[0-9A-Z]{3,9})\b", last["text"].upper())
            if table and "jde_query" in names:
                calls.append(self._call("jde_query", {"table": table.group(1), "max_rows": 5}))
            if not calls:
                return {"text": "Mock model: the runner offers no tools I can use.", "tool_calls": []}
            return {"text": "Mock model: checking the runner" + (f" and reading {table.group(1)}" if table else "")
                            + ".", "tool_calls": calls}
        results = []
        for m in reversed(messages):
            if m["role"] != "tool":
                break
            results.append(f"- {m['name']}: {'error' if m.get('is_error') else 'ok'} - {m['content'][:300]}")
        return {"text": "Mock model summary:\n" + "\n".join(reversed(results)), "tool_calls": []}

    def _call(self, name: str, args: dict) -> dict:
        self.n += 1
        return {"id": f"mock_{self.n}", "name": name, "args": args}


def make_model(s: ModelSettings):
    return {"anthropic": AnthropicModel, "openai": OpenAIModel, "mock": MockModel}[s.provider](s)
