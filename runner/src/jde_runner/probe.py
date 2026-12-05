"""Environment checks: before attaching (files, Python, release) and after (session, a sample read)."""
from __future__ import annotations

import os
import struct
import sys

from .config import Profile
from .kernel import Backend, KernelError


def _check(name: str, ok: bool, detail: str = "") -> dict:
    return {"check": name, "ok": ok, "detail": detail}


def release_matches(found: str | None, wanted: str) -> bool:
    return bool(found) and (found == wanted or found.startswith(wanted + "."))


def static_checks(profile: Profile) -> list[dict]:
    if profile.backend == "fake":
        return [_check("backend", True, f"fake fixture {profile.fake_fixture}")]
    from .kernel.winver import file_version, tools_release_from
    out = [_check("windows", sys.platform == "win32", sys.platform),
           _check("python 64-bit", struct.calcsize("P") * 8 == 64, sys.version.split()[0])]
    kernel = os.path.join(profile.system_bin or "", "jdekrnl.dll")
    present = os.path.exists(kernel)
    out.append(_check("client kernel", present, kernel))
    if present:
        raw = file_version(kernel)
        version = tools_release_from(raw)
        if version is None:
            out.append(_check("tools release", True, f"{profile.tools_release} as declared in the profile; the "
                                                     f"client binaries carry no release number (confirm it in the "
                                                     f"fat client's Help > About)"))
        else:
            out.append(_check("tools release", release_matches(version, profile.tools_release),
                              f"kernel {version}, supported {profile.tools_release}.x"))
    return out


def kernel_checks(backend: Backend, profile: Profile) -> list[dict]:
    info = backend.session_info()
    out = [_check("session", True, f"environment {info.get('environment') or 'unknown'}")]
    release = info.get("release")
    if release:
        out.append(_check("tools release", release_matches(release, profile.tools_release),
                          f"kernel {release}, supported {profile.tools_release}.x"))
    try:
        cols = backend.columns("F0010", None)
        out.append(_check("table read", bool(cols), f"F0010 has {len(cols)} columns"))
    except KernelError as e:
        out.append(_check("table read", False, str(e)))
    return out


def summarize(checks: list[dict]) -> dict:
    return {"ok": all(c["ok"] for c in checks), "checks": checks}
