"""AIS access for the runner: settings, REST client, Orchestrator Studio services, Credential Manager storage.

Only HTTP(S) is used here; nothing in this package opens the E1 kernel session.
"""
from __future__ import annotations

from .client import AisClient, AisError, AisSettings, UrllibTransport
from .credentials import CredentialError, MemoryCredentialStore, WindowsCredentialStore, default_store
from .studio import StudioClient

__all__ = ["AisClient", "AisError", "AisSettings", "UrllibTransport", "StudioClient", "CredentialError",
           "MemoryCredentialStore", "WindowsCredentialStore", "default_store", "writable"]


def writable(environment: str, write_environments) -> bool:
    """An AIS environment is writable when it, or its fat-client name, is a policy write environment. AIS uses the
    web (HTML) environment names, which carry a leading J: JDV920 is the web name of DV920."""
    env = (environment or "").strip().upper()
    allowed = {e.strip().upper() for e in write_environments if e.strip()}
    return bool(env) and (env in allowed or (env[:1] == "J" and env[1:] in allowed))
