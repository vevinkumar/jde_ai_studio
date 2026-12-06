"""Instance profile (what is installed on this machine) and local policy (what the runner may do)."""
from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_RELEASE = "9.2.26"
BACKENDS = ("jdb", "fake")
MODES = ("read", "build")
ALWAYS_REFUSED = frozenset({"checkin", "promote", "delete", "status_change", "transfer", "load_project_from_par"})
# Extended features a policy can switch on (off unless listed in "extended_features"; see PROVENANCE.md):
#   app_run   headless application runs through the client's local web launch (localweb.dll)
#   busbuild  NER/TER C generation (CompilER.dll) and BusBuild's command-file link
EXTENDED_FEATURES = ("app_run", "busbuild")


class ConfigError(Exception):
    """A profile or policy file is missing, malformed or outside the supported scope."""


class PolicyError(Exception):
    """A request is not allowed by the local policy."""


def _read_json(path: Path, what: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"{what} not found: {path}") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{what} {path} is not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{what} {path} must be a JSON object")
    return data


def _number(section: dict, key: str, default: float, low: float, high: float, what: str) -> float:
    value = section.get(key, default)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not low <= value <= high:
        raise ConfigError(f"{what}: {key} must be a number from {low} to {high}")
    return value


@dataclass(frozen=True)
class Profile:
    name: str
    tools_release: str
    backend: str
    system_bin: str | None
    fake_fixture: Path | None
    work_dir: Path
    wait_seconds: float
    job_timeout_seconds: float
    max_rows: int
    source: Path
    sections: dict = None          # other top-level sections (e.g. "ais", "omw", "ube"), read by feature modules

    def section(self, name: str) -> dict:
        value = (self.sections or {}).get(name) or {}
        return value if isinstance(value, dict) else {}

    def summary(self) -> dict:
        return {"name": self.name, "tools_release": self.tools_release, "backend": self.backend,
                "system_bin": self.system_bin, "wait_seconds": self.wait_seconds,
                "job_timeout_seconds": self.job_timeout_seconds, "max_rows": self.max_rows}


def load_profile(path: str | Path) -> Profile:
    path = Path(path).resolve()
    what = "profile"
    d = _read_json(path, what)
    name = d.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{what}: name is required")
    release = str(d.get("tools_release", ""))
    if release != SUPPORTED_RELEASE and not release.startswith(SUPPORTED_RELEASE + "."):
        raise ConfigError(f"{what}: tools_release {release!r} is not supported (supported: {SUPPORTED_RELEASE}.x)")
    backend = d.get("backend")
    if backend not in BACKENDS:
        raise ConfigError(f"{what}: backend must be one of {', '.join(BACKENDS)}")
    client = d.get("client") or {}
    system_bin = client.get("system_bin")
    if backend == "jdb" and not system_bin:
        raise ConfigError(f"{what}: client.system_bin is required for the jdb backend")
    fixture = None
    if backend == "fake":
        if not d.get("fake_fixture"):
            raise ConfigError(f"{what}: fake_fixture is required for the fake backend")
        fixture = (path.parent / d["fake_fixture"]).resolve()
    runner = d.get("runner") or {}
    return Profile(
        name=name.strip(),
        tools_release=release,
        backend=backend,
        system_bin=system_bin,
        fake_fixture=fixture,
        work_dir=(path.parent / runner.get("work_dir", "work")).resolve(),
        wait_seconds=_number(runner, "wait_seconds", 45, 1, 600, what),
        job_timeout_seconds=_number(runner, "job_timeout_seconds", 900, 5, 7200, what),
        max_rows=int(_number(runner, "max_rows", 5000, 1, 100000, what)),
        source=path,
        sections={k: v for k, v in d.items()
                  if k not in ("name", "tools_release", "backend", "client", "fake_fixture", "runner")},
    )


def _str_list(d: dict, key: str, what: str) -> tuple[str, ...]:
    value = d.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{what}: {key} must be a list of non-empty strings")
    return tuple(v.strip() for v in value)


@dataclass(frozen=True)
class Policy:
    mode: str
    allowed_datasources: tuple[str, ...]
    write_environments: tuple[str, ...]
    project_patterns: tuple[str, ...]
    custom_system_codes: tuple[str, ...]
    refused_actions: frozenset[str]
    source: Path
    extended: tuple[str, ...] = ()

    def allows_feature(self, name: str) -> bool:
        return not name or name in self.extended

    def datasource_allowed(self, datasource: str | None) -> bool:
        if not datasource:
            return True
        ds = datasource.strip().casefold()
        return any(fnmatch.fnmatchcase(ds, p.casefold()) for p in self.allowed_datasources)

    def check_datasource(self, datasource: str | None) -> None:
        if not self.datasource_allowed(datasource):
            raise PolicyError(f"data source {datasource!r} is not allowed by the local policy")

    def is_refused(self, action: str) -> bool:
        return action in self.refused_actions

    def summary(self) -> dict:
        return {"mode": self.mode, "allowed_datasources": list(self.allowed_datasources),
                "write_environments": list(self.write_environments),
                "project_patterns": list(self.project_patterns),
                "custom_system_codes": list(self.custom_system_codes),
                "refused_actions": sorted(self.refused_actions),
                "extended_features": list(self.extended)}


def load_policy(path: str | Path) -> Policy:
    path = Path(path).resolve()
    what = "policy"
    d = _read_json(path, what)
    mode = d.get("mode", "read")
    if mode not in MODES:
        raise ConfigError(f"{what}: mode must be one of {', '.join(MODES)}")
    codes = _str_list(d, "custom_system_codes", what) or ("55", "56", "57", "58", "59")
    for c in codes:
        if not (c.isdigit() and 55 <= int(c) <= 59):
            raise ConfigError(f"{what}: custom system code {c!r} is outside 55-59")
    extended = tuple(dict.fromkeys(_str_list(d, "extended_features", what)))
    for u in extended:
        if u not in EXTENDED_FEATURES:
            raise ConfigError(f"{what}: extended_features: unknown {u!r} (known: {', '.join(EXTENDED_FEATURES)})")
    return Policy(
        mode=mode,
        allowed_datasources=_str_list(d, "allowed_datasources", what),
        write_environments=tuple(e.upper() for e in _str_list(d, "write_environments", what)),
        project_patterns=tuple(p.upper() for p in _str_list(d, "project_patterns", what)),
        custom_system_codes=codes,
        refused_actions=ALWAYS_REFUSED | set(_str_list(d, "refused_actions", what)),
        source=path,
        extended=extended,
    )
