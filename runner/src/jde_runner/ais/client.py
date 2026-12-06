"""AIS REST client: settings from the profile, an HTTP transport, sign-on and the documented AIS services.

  AisSettings.from_profile(profile)        the profile's "ais" section, checked
  AisClient(settings, password)            /jderest/defaultconfig, /jderest/v2/tokenrequest, /jderest/v2/formservice
  StudioClient(settings, password)         the Orchestrator Studio services (/jderest/studio/...), see studio.py

Every call goes through a transport (UrllibTransport by default) with request(method, url, headers, body, timeout)
-> (status, text); tests pass their own.
"""
from __future__ import annotations

import http.cookiejar
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

DEFAULT_TIMEOUT = 120
DEFAULT_ROLE = "*ALL"
DEVICE_NAME = "JDE-AI-Studio-Runner"


class AisError(Exception):
    """An AIS call failed; the message says which call and why."""


@dataclass(frozen=True)
class AisSettings:
    url: str
    user: str
    environment: str = ""          # AIS (web) environment name, e.g. JDV920; empty = the AIS default
    role: str = DEFAULT_ROLE
    timeout_seconds: float = DEFAULT_TIMEOUT
    allow_http: bool = False       # plain http only when the profile allows it (or for localhost)
    use_system_proxy: bool = True
    ca_file: str = ""              # extra CA bundle for an https AIS server with an internal certificate

    @classmethod
    def from_profile(cls, profile) -> "AisSettings":
        sec = profile.section("ais")
        url = str(sec.get("url") or "").strip().rstrip("/")
        user = str(sec.get("user") or "").strip().upper()
        if not url or not user:
            raise AisError("the profile has no ais.url and ais.user (see docs/ais-orch.md)")
        timeout = sec.get("timeout_seconds", DEFAULT_TIMEOUT)
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 5 <= timeout <= 900:
            raise AisError("ais.timeout_seconds must be a number from 5 to 900")
        s = cls(url=url, user=user, environment=str(sec.get("environment") or "").strip().upper(),
                role=str(sec.get("role") or DEFAULT_ROLE).strip(), timeout_seconds=timeout,
                allow_http=bool(sec.get("allow_http", False)),
                use_system_proxy=str(sec.get("proxy", "system")).lower() != "none",
                ca_file=str(sec.get("ca_file") or ""))
        s.check_url()
        return s

    def check_url(self) -> None:
        parts = urllib.parse.urlsplit(self.url)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise AisError(f"ais.url must be https://host:port ({self.url})")
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise AisError(f"ais.url is the server's base URL without a path ({self.url})")
        local = parts.hostname.lower() in ("localhost", "127.0.0.1", "::1")
        if parts.scheme.lower() == "http" and not (self.allow_http or local):
            raise AisError(f"{self.url} is plain http: the password would cross the network unencrypted; use "
                           "https, or set ais.allow_http to true if the CNC administrator accepts that")

    @property
    def insecure(self) -> bool:
        return urllib.parse.urlsplit(self.url).scheme.lower() == "http"


class UrllibTransport:
    """HTTP(S) with a cookie jar (the AIS session cookie), optional extra CA bundle and proxy choice."""

    def __init__(self, use_system_proxy: bool = True, ca_file: str = ""):
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())]
        if not use_system_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if ca_file:
            handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file)))
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")
        except urllib.error.URLError as e:
            raise AisError(f"{url}: {e.reason}") from None
        except (TimeoutError, OSError) as e:
            raise AisError(f"{url}: {e}") from None


def _message(text: str) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return text.strip()[:400]
    if isinstance(data, dict):
        return str(data.get("message") or data.get("errorText") or data.get("exception") or text)[:400]
    return text[:400]


class _Base:
    def __init__(self, settings: AisSettings, password: str = "", transport=None):
        self.settings = settings
        self.url = settings.url
        self.password = password
        self.transport = transport or UrllibTransport(settings.use_system_proxy, settings.ca_file)
        self.token = None
        self.environment = settings.environment
        self.username = settings.user
        self.address_number = ""

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "Accept": "application/json"}

    def call(self, path: str, body=None, method: str = "POST"):
        """One AIS call -> parsed JSON (dict or list). Raises AisError on HTTP errors and service exceptions."""
        data = None if method == "GET" else json.dumps(body if body is not None else {}).encode("utf-8")
        status, text = self.transport.request(method, self.url + path, self._headers(), data,
                                              self.settings.timeout_seconds)
        if status >= 400:
            raise AisError(f"{path}: HTTP {status}: {_message(text)}")
        try:
            res = json.loads(text) if text.strip() else {}
        except ValueError:
            raise AisError(f"{path}: the answer is not JSON: {text[:200]}") from None
        if isinstance(res, dict) and res.get("exception"):
            raise AisError(f"{path}: {res.get('message') or res.get('exception')}")
        return res

    def config(self) -> dict:
        """The AIS server's default configuration (release, default environment)."""
        res = self.call("/jderest/defaultconfig", method="GET")
        return res if isinstance(res, dict) else {}

    def _signed_on(self, res: dict) -> dict:
        info = res.get("userInfo") or {}
        if not info.get("token"):
            raise AisError("sign-on: no token in the answer")
        self.token = info["token"]
        self.environment = str(res.get("environment") or self.environment or "").upper()
        self.username = str(res.get("username") or info.get("username") or self.settings.user)
        self.address_number = str(info.get("addressNumber") or "")
        return {"user": self.username, "environment": self.environment, "role": res.get("role") or "",
                "address_number": self.address_number}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.logout()


class AisClient(_Base):
    """The documented AIS services: token request (v2), form service (v2), logout."""

    def _headers(self) -> dict:
        h = super()._headers()
        h["jde-AIS-Auth-Device"] = DEVICE_NAME
        if self.token:
            h["jde-AIS-Auth"] = self.token
        return h

    def login(self) -> dict:
        if not self.password:
            raise AisError("no saved AIS password: run python -m jde_runner ais-login in a terminal")
        body = {"username": self.settings.user, "password": self.password, "deviceName": DEVICE_NAME,
                "role": self.settings.role}
        if self.environment:
            body["environment"] = self.environment
        return self._signed_on(self.call("/jderest/v2/tokenrequest", body))

    def logout(self) -> None:
        if self.token:
            try:
                self.call("/jderest/v2/tokenrequest/logout", {"token": self.token})
            except AisError:
                pass
            self.token = None

    def form_request(self, request: dict) -> dict:
        """POST /jderest/v2/formservice with the signed-on token."""
        if not self.token:
            raise AisError("form request: not signed on")
        body = dict(request, token=self.token, deviceName=DEVICE_NAME)
        res = self.call("/jderest/v2/formservice", body)
        if not isinstance(res, dict):
            raise AisError("form request: the answer is not an object")
        return res
