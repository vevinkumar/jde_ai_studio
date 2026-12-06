"""Build an Orchestrator Studio import zip from a definition."""
from __future__ import annotations

import io
import time
import xml.etree.ElementTree as ET
import zipfile

from .definition import DefinitionError, check
from .lint import lint
from .reader import DIRS
from .xmlgen import MAKERS, orchestration_xml, rule_xml

ZIP_DATE = (1980, 1, 1, 0, 0, 0)      # fixed entry dates: the same definition and timestamp give the same bytes


def files(d: dict, now: str) -> dict:
    """{zip entry: XML text} for a checked definition."""
    out = {}
    for s in d["all_steps"]:
        if s["type"] in MAKERS:
            out[f"ServiceRequests/{s['name']}.xml"] = MAKERS[s["type"]](s, now)
        elif s["type"] == "rule":
            out[f"Rules/{s['name']}.xml"] = rule_xml(s, now)
    out[f"Orchestrations/{d['name']}.xml"] = orchestration_xml(d, now)
    for name, text in out.items():
        try:
            ET.fromstring(text.encode("utf-8"))
        except ET.ParseError as e:
            raise DefinitionError(f"{name}: generated XML is not well-formed ({e})") from None
    return out


def pack(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in DIRS[::-1]:
            if d != "Rules/" or any(n.startswith(d) for n in entries):
                z.writestr(zipfile.ZipInfo(d, ZIP_DATE), "")
        for name, text in entries.items():
            info = zipfile.ZipInfo(name, ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


def build(definition: dict, timestamp: float | None = None) -> bytes:
    """Definition -> import zip (bytes). Raises DefinitionError for definition problems and for lint errors of the
    generated zip. `timestamp` (seconds since the epoch) fixes updateTime and placeholder OMW names."""
    ts = time.time() if timestamp is None else timestamp
    d = check(definition, ts)
    data = pack(files(d, str(int(ts * 1000))))
    res = lint(data, d["version"])
    if res["errors"]:
        raise DefinitionError("\n".join(res["errors"]))
    return data


def objects(definition: dict, timestamp: float | None = None) -> list:
    """The UDOs a definition builds or uses: [{type, name, omw, in_zip}] (OMW placeholders as build assigns them
    for the same timestamp)."""
    d = check(definition, time.time() if timestamp is None else timestamp)
    kinds = {"rule": "RULE", "orchestration": "ORCH"}
    out, seen = [{"type": "ORCH", "name": d["name"], "omw": d["omw"], "in_zip": True}], set()
    for s in d["all_steps"]:
        if s["name"] not in seen:
            seen.add(s["name"])
            out.append({"type": kinds.get(s["type"], "SREQ"), "name": s["name"], "omw": s["omw"],
                        "in_zip": s["type"] not in ("existing", "orchestration")})
    return out
