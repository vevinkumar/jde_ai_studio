"""Studio settings (studio.json). API keys are read from environment variables, never from the file."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

PROVIDERS = ("mock", "anthropic", "openai")
APPROVAL_MODES = ("writes", "all")


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class ModelSettings:
    provider: str
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    max_tokens: int = 4096
    timeout_seconds: float = 120

    def api_key(self) -> str:
        if self.provider == "mock":
            return ""
        name = self.api_key_env or ("ANTHROPIC_API_KEY" if self.provider == "anthropic" else "OPENAI_API_KEY")
        key = os.environ.get(name, "").strip()
        if not key:
            raise SettingsError(f"set the environment variable {name} to the model API key")
        return key

    def summary(self) -> dict:
        return {"provider": self.provider, "model": self.model, "base_url": self.base_url}


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    public_url: str | None
    data_dir: Path
    approval: str
    model: ModelSettings
    source: Path | None = field(default=None)


def load_settings(path: str | Path | None) -> Settings:
    d: dict = {}
    base = Path.cwd()
    if path:
        p = Path(path).resolve()
        try:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise SettingsError(f"settings file not found: {p}") from None
        except json.JSONDecodeError as e:
            raise SettingsError(f"{p} is not valid JSON: {e}") from None
        base = p.parent
    listen = d.get("listen") or {}
    m = d.get("model") or {"provider": "mock"}
    provider = m.get("provider", "mock")
    if provider not in PROVIDERS:
        raise SettingsError(f"model.provider must be one of {', '.join(PROVIDERS)}")
    if provider != "mock" and not m.get("model"):
        raise SettingsError("model.model is required (the provider's model name)")
    approval = d.get("approval", "writes")
    if approval not in APPROVAL_MODES:
        raise SettingsError(f"approval must be one of {', '.join(APPROVAL_MODES)}")
    port = listen.get("port", 8700)
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise SettingsError("listen.port must be a port number")
    return Settings(
        host=listen.get("host", "127.0.0.1"),
        port=port,
        public_url=(d.get("public_url") or None),
        data_dir=(base / d.get("data_dir", "data")).resolve(),
        approval=approval,
        model=ModelSettings(provider=provider, model=m.get("model"), base_url=m.get("base_url"),
                            api_key_env=m.get("api_key_env"), max_tokens=int(m.get("max_tokens", 4096)),
                            timeout_seconds=float(m.get("timeout_seconds", 120))),
        source=Path(path).resolve() if path else None,
    )
