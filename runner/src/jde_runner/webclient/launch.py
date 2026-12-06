"""Launch URL of the local web client, and the HTTP connection to it.

EXTENDED FEATURE "app_run" (policy: extended_features). The fat client runs applications in its
development web client: localweb.dll composes a VCServlet URL that signs the client's own session on to the web
server configured in jde.ini [LOCALWEB]. That web server then reads the application's specs from this client, so a
form runs with the local specs of the path code (objects that are checked out or restored and not checked in).

localweb.dll exports createJDELaunchHTMLAPP; the methods of the object it returns and the routine that composes
the launch parameters are internal to the DLL. Their positions are kept per tools release in LAYOUTS and the tool
refuses a release without an entry. See docs/provenance/runner-app.md.
"""
from __future__ import annotations

import http.cookiejar
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from .form import AppRunError

# Positions inside localweb.dll per tools release (major.minor.update): vtable byte offsets of the launch object's
# methods, the RVA of the parameter composer, and the object offset that holds the composed URL.
LAYOUTS = {
    "9.2.26": {"close": 0x08, "set_form": 0x28, "set_version": 0x38, "set_user": 0x70, "compose_url": 0x90,
               "compose_params_rva": 0x3A80, "url_field": 0x350},
}
# Method 0x98 of the launch object opens a browser; it is never called.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 "
              "Safari/537.36")


def layout_for(release: str) -> dict:
    key = ".".join((release or "").split(".")[:3])
    if key not in LAYOUTS:
        raise AppRunError(f"headless application runs are not available for tools release {release or 'unknown'} "
                          f"(known: {', '.join(LAYOUTS)})")
    return LAYOUTS[key]


def compose_url(backend, release: str, app: str, form: str, version: str = "") -> str:
    """The launch URL for app/form/version, signed on as the attached session's user. Windows only."""
    import ctypes as C
    lay = layout_for(release)
    path = os.path.join(backend.system_bin, "localweb.dll")
    if not os.path.exists(path):
        raise AppRunError(f"localweb.dll not found in {backend.system_bin}")
    dll = C.WinDLL(path)
    create = getattr(dll, "createJDELaunchHTMLAPP", None)
    if create is None:
        raise AppRunError("localweb.dll has no createJDELaunchHTMLAPP")
    create.restype, create.argtypes = C.c_void_p, [C.c_wchar_p, C.c_int]
    obj = create(app, 1)
    if not obj:
        raise AppRunError("createJDELaunchHTMLAPP failed")
    table = C.cast(C.c_void_p(obj), C.POINTER(C.POINTER(C.c_void_p)))[0]

    def method(offset, *argtypes):
        return C.WINFUNCTYPE(C.c_int, C.c_void_p, *argtypes)(table[offset // 8])

    try:
        method(lay["set_form"], C.c_wchar_p)(obj, form)
        if version:
            method(lay["set_version"], C.c_wchar_p)(obj, version)
        method(lay["set_user"], C.c_void_p)(obj, backend.huser)
        C.WINFUNCTYPE(None, C.c_void_p)(dll._handle + lay["compose_params_rva"])(obj)
        method(lay["compose_url"])(obj)
        p = C.cast(C.c_void_p(obj + lay["url_field"]), C.POINTER(C.c_void_p))[0]
        url = C.wstring_at(p) if p else ""
    finally:
        method(lay["close"])(obj)
    if "VCServlet" not in url:
        raise AppRunError("no launch URL was composed; check jde.ini [LOCALWEB] (webhostname, webport, "
                          "AppServerInstalled=1) on this client")
    return route_client_address(url)


def route_client_address(url: str) -> str:
    """The web server calls back to ClientAddress for the specs. The client advertises its first network
    interface; use the local address that routes to the web server instead (several NICs, VPN)."""
    host = urllib.parse.urlsplit(url).hostname
    if not host:
        return url
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 9))                        # no packet is sent for a UDP connect
            local = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return url
    return re.sub(r"ClientAddress=[^&]*", "ClientAddress=" + local, url)


class Http:
    """Cookie-keeping HTTP for one application run (the web server's session cookie)."""

    def __init__(self, timeout: float = 180, proxy: str = "system"):
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())]
        if proxy == "none":
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)
        self.opener.addheaders = [("User-Agent", USER_AGENT), ("Accept", "text/html,application/xhtml+xml,*/*")]
        self.timeout = timeout

    def open(self, url: str, data: bytes | None = None) -> str:
        req = urllib.request.Request(url, data=data)
        if data is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise AppRunError(f"the web client answered HTTP {e.code}; check that the web server can reach this "
                              "client (ClientAddress and JDENET port), the form name, and the web server log") from None
        except (urllib.error.URLError, OSError) as e:
            raise AppRunError(f"cannot reach the local web client: {e}") from None
