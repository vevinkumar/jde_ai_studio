"""What an Orchestrator Studio import zip holds: its UDOs and their Groovy scripts (for the import check).

The full checks (lint) run in the Studio before the zip is sent; this module only reads what the import needs and
refuses zips that are not plain Studio exports.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile

DIRS = ("Orchestrations/", "ServiceRequests/", "Rules/")
ROOT_TYPES = {"Orchestration": "ORCH", "ServiceRequest": "SREQ", "Rule": "RULE"}
MAX_ENTRIES = 500
MAX_TOTAL_BYTES = 50_000_000


class UdoZipError(ValueError):
    """The zip is not an Orchestrator Studio import zip this runner accepts."""


def read(data: bytes) -> dict:
    """{'objects': [{type, name, omw, file}], 'scripts': {entry file name (lower case): [groovy source, ...]},
    'orchestrations': [names]}"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise UdoZipError(f"not a zip file ({e})") from None
    objects, scripts = [], {}
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise UdoZipError("the zip is too large for an Orchestrator Studio import")
        for info in infos:
            name = info.filename
            if name.endswith("/"):
                if name not in DIRS:
                    raise UdoZipError(f"unexpected folder {name} (only {', '.join(DIRS)})")
                continue
            if not name.startswith(DIRS) or "/" in name.split("/", 1)[1] or not name.lower().endswith(".xml"):
                raise UdoZipError(f"unexpected entry {name} (only XML files in {', '.join(DIRS)})")
            raw = z.read(info).decode("utf-8-sig")
            if re.search(r"<!(DOCTYPE|ENTITY)", raw):
                raise UdoZipError(f"{name}: document type declarations are not allowed")
            try:
                root = ET.fromstring(raw.encode("utf-8"))
            except ET.ParseError as e:
                raise UdoZipError(f"{name}: not well-formed XML ({e})") from None
            kind = ROOT_TYPES.get(root.tag)
            if kind is None:
                raise UdoZipError(f"{name}: root <{root.tag}> is not an orchestration, service request or rule")
            udo = (root.findtext("name") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_]{1,50}", udo):
                raise UdoZipError(f"{name}: UDO name {udo!r} is missing or invalid")
            objects.append({"type": kind, "name": udo, "omw": (root.findtext("omwObjectName") or "").strip(),
                            "file": name})
            codes = [e.text or "" for e in root.iter("groovyMethod")]
            if codes:
                scripts[name.split("/")[-1].lower()] = codes
    if not objects:
        raise UdoZipError("the zip holds no orchestration, service request or rule")
    return {"objects": objects, "scripts": scripts,
            "orchestrations": [o["name"] for o in objects if o["type"] == "ORCH"]}


def fingerprint(script: str) -> str:
    """A distinctive line of a script, to look for in what the Studio stored."""
    lines = [ln.strip() for ln in script.splitlines()
             if len(ln.strip()) > 25 and not ln.strip().startswith(("//", "import"))]
    return lines[len(lines) // 2] if lines else ""


def contains(obj, needle: str) -> bool:
    if isinstance(obj, str):
        return needle in obj
    if isinstance(obj, dict):
        return any(contains(v, needle) for v in obj.values())
    if isinstance(obj, list):
        return any(contains(v, needle) for v in obj)
    return False
