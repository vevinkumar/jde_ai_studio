"""Object PARs on the runner side: checks, spec record counts, staging plans, object librarian rows and the
source/header files a PAR carries. Pure Python; the kernel calls are in kernel/omw.py.

An object PAR is a zip with specs.zip (one XML file per spec record, in folders named after the spec type), the
object librarian rows as F9860.xml / F9862.xml, and for C business functions the source and header files in
source/, include/, source64/ and include64/.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

# Spec types (specencapstructures.h, JDESPEC_TYPE).
SPEC_TYPES = {"BUSFUNC": 1, "BUSVIEW": 2, "DDCLMN": 3, "DDDICT": 4, "DDKEYD": 5, "DDKEYH": 6, "DDTABL": 7,
              "DDTEXT": 8, "DSTMPL": 9, "FDASPEC": 10, "FDATEXT": 11, "GBRLINK": 12, "GBRSPEC": 13, "POTEXT": 22,
              "RDASPEC": 23, "RDATEXT": 24, "SMRTTMPL": 25, "SVRDTL": 26, "SVRHDR": 27}
# Spec types whose primary key starts with the object name, and how many leading spec file name tokens form the
# delete key (RDASPEC/R55DEMO1.+.3.1.1.0.0.xml -> report, version).
NAME_KEYS = {"BUSVIEW": 1, "DDCLMN": 1, "DDKEYD": 1, "DDKEYH": 1, "DDTABL": 1, "DSTMPL": 1,
             "FDASPEC": 1, "FDATEXT": 1, "POTEXT": 1, "SMRTTMPL": 1, "SVRDTL": 1, "SVRHDR": 1, "RDASPEC": 2,
             "RDATEXT": 2}
# GBRLINK product types: 2 = batch application.
PRODUCT_UBE = 2
SOURCE_DIRS = ("source", "include", "source64", "include64")
HEADER_DIRS = ("include", "include64")
FILE_NAME = re.compile(r"[A-Za-z0-9_]{1,40}\.[ch]")


class ParError(ValueError):
    """A PAR or specs zip is not usable as given."""


# -- transport --------------------------------------------------------------------------------------------------
def decode_b64(data: str, sha256: str | None, what: str) -> bytes:
    """Bytes of a base64 argument; the SHA-256 (hex) of the decoded bytes must match when given."""
    try:
        raw = base64.b64decode(data or "", validate=True)
    except (binascii.Error, ValueError):
        raise ParError(f"{what}: not valid base64") from None
    if not raw:
        raise ParError(f"{what} is empty")
    if sha256 is not None:
        got = hashlib.sha256(raw).hexdigest()
        if got != str(sha256).strip().lower():
            raise ParError(f"{what}: SHA-256 mismatch (got {got}); the content changed after it was approved")
    return raw


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _zip(data: bytes, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ParError(f"{what} is not a zip file") from None


def _xml_text(raw: bytes) -> str:
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    return raw.decode(enc, "replace")


# -- object PAR -------------------------------------------------------------------------------------------------
def check_par(par: bytes, obj: str) -> None:
    """The PAR is an object PAR of obj: it has specs.zip and an F9860.xml naming the object."""
    z = _zip(par, "the PAR")
    names = set(z.namelist())
    missing = {"specs.zip", "F9860.xml"} - names
    if missing:
        raise ParError(f"not an object PAR (missing {', '.join(sorted(missing))})")
    rows = ol_rows(par)["F9860"]
    if len(rows) != 1 or rows[0].get("SIOBNM", "").strip().upper() != obj.upper():
        raise ParError(f"the PAR's F9860.xml is not one row of {obj}")
    _zip(z.read("specs.zip"), "the PAR's specs.zip")


def ol_rows(par: bytes) -> dict:
    """{'F9860': [{column: text}], 'F9862': [...]} from the PAR's object librarian XML files."""
    z = _zip(par, "the PAR")
    out = {}
    for n in ("F9860", "F9862"):
        if f"{n}.xml" in z.namelist():
            try:
                root = ET.fromstring(_xml_text(z.read(f"{n}.xml")))
            except ET.ParseError as e:
                raise ParError(f"the PAR's {n}.xml is not valid XML: {e}") from None
            out[n] = [{c.get("name"): (c.text or "") for c in row} for row in root]
    out.setdefault("F9860", [])
    return out


def checked_ol_rows(par: bytes, obj: str) -> dict:
    """ol_rows of a PAR whose F9860 is one row of obj and whose F9862 rows all belong to obj."""
    tabs = ol_rows(par)
    if len(tabs["F9860"]) != 1 or tabs["F9860"][0].get("SIOBNM", "").strip().upper() != obj.upper():
        raise ParError(f"the PAR's F9860.xml is not one row of {obj}")
    for cols in tabs.get("F9862", []):
        if cols.get("SIOBNM", "").strip().upper() != obj.upper():
            raise ParError(f"the PAR of {obj} holds an F9862 row of {cols.get('SIOBNM')}")
    return tabs


def specs_zip(par: bytes) -> bytes:
    """The specs.zip of a PAR (or the bytes themselves when they already are a specs zip)."""
    z = _zip(par, "the PAR")
    return z.read("specs.zip") if "specs.zip" in z.namelist() else par


def spec_counts(data: bytes) -> dict:
    """{spec type: {spec file name: records}} of a PAR or specs.zip. A spec file is one record; a GBRSPEC file
    is one event with one record per event rule line (the records the spec API returns for it)."""
    specs = _zip(specs_zip(data), "specs.zip")
    out: dict = {}
    for n in specs.namelist():
        folder, _, fname = n.partition("/")
        if not fname:
            continue
        if folder == "GBRSPEC":
            try:
                recs = len(ET.fromstring(specs.read(n)))
            except ET.ParseError as e:
                raise ParError(f"{n} is not valid XML: {e}") from None
        else:
            recs = 1
        out.setdefault(folder, {})[fname[:-4] if fname.endswith(".xml") else fname] = recs
    return out


def count_summary(want: dict, got: dict) -> dict:
    """{type: {'par': [files, records], 'loaded': [files, records]}} for the result."""
    return {t: {"par": [len(want.get(t, {})), sum(want.get(t, {}).values())],
                "loaded": [len(got.get(t, {})), sum(got.get(t, {}).values())]}
            for t in sorted(set(want) | set(got))}


def count_diffs(want: dict, got: dict) -> list[str]:
    """Spec types whose files or record counts differ between the PAR (want) and the saved object (got)."""
    out = []
    for t in sorted(set(want) | set(got)):
        w, g = want.get(t, {}), got.get(t, {})
        if w == g:
            continue
        msg = f"{t}: PAR {len(w)} files / {sum(w.values())} records, loaded {len(g)} / {sum(g.values())}"
        missing, extra = sorted(set(w) - set(g)), sorted(set(g) - set(w))
        changed = sorted(n for n in set(w) & set(g) if w[n] != g[n])
        for label, names in (("missing", missing), ("not in the PAR", extra), ("record count differs", changed)):
            if names:
                msg += f"; {label}: {', '.join(names[:5])}" + (f" (+{len(names) - 5})" if len(names) > 5 else "")
        out.append(msg)
    return out


# -- staging plan ------------------------------------------------------------------------------------------------
def stage_plan(specs: bytes) -> dict:
    """How the save location's spec tables are made equal to a specs zip.

    Returns {'by_type': {type: [file names]}, 'deletes': {type: set of key tuples}, 'links': set of
    (product, object, version) whose saved event rules must also be deleted, 'want': spec_counts}.
    Delete keys come from the spec file names: the object name (and version) for name-keyed types, (product,
    application, version) for GBRLINK, the event key for GBRSPEC. A batch application always drops its own
    links (product 2, report, version), so event rules of an older state never survive.
    """
    z = _zip(specs, "specs.zip")
    by_type: dict[str, list[str]] = {}
    for n in z.namelist():
        folder, _, fname = n.partition("/")
        if not fname:
            continue
        if folder not in SPEC_TYPES:
            raise ParError(f"spec type {folder} is not supported ({n})")
        by_type.setdefault(folder, []).append(fname[:-4] if fname.endswith(".xml") else fname)
    deletes: dict[str, set] = {t: set() for t in by_type}
    for t, files in by_type.items():
        for f in files:
            tok = f.split(".")
            if t in NAME_KEYS:
                if len(tok) < NAME_KEYS[t]:
                    raise ParError(f"spec file name {t}/{f} has too few key parts")
                deletes[t].add(tuple(tok[:NAME_KEYS[t]]))
            elif t == "GBRLINK":
                if len(tok) < 3 or not tok[0].isdigit():
                    raise ParError(f"spec file name GBRLINK/{f} is not product.application.version...")
                deletes[t].add((int(tok[0]), tok[1], tok[2]))
            elif t == "GBRSPEC":
                deletes[t].add((f,))
            else:
                raise ParError(f"no delete rule for spec type {t}")
    for f in by_type.get("RDASPEC", ()):
        tok = f.split(".")
        deletes.setdefault("GBRLINK", set()).add((PRODUCT_UBE, tok[0], tok[1]))
    return {"by_type": by_type, "deletes": deletes, "links": set(deletes.get("GBRLINK", set())),
            "want": spec_counts(specs)}


def stage_order(deletes: dict, by_type: dict) -> list[str]:
    """Event rules first (they are committed per event), then every other type."""
    order = sorted(deletes, key=lambda t: (t != "GBRSPEC", t))
    return order + [t for t in sorted(by_type) if t not in order]


# -- version specs ------------------------------------------------------------------------------------------------
PODATA_DIR = "PODATA"
PO_TEMPLATE = re.compile(r"[A-Z0-9_]{1,10}")


def version_zip(specs: bytes, report: str, version: str) -> dict:
    """{'keys': override keys, 'po': processing option document or None} of a version specs zip.

    RDASPEC records of report|version only: (1,) the version header, (6, section) sequencing, (7, section) data
    selection. PODATA/<OBJ>.<VER>.json holds the processing option values (see check_po_doc)."""
    z = _zip(specs, "the version specs zip")
    keys: set = set()
    po = None
    names = [n for n in z.namelist() if not n.endswith("/")]
    if version == "+":
        raise ParError("the template version (+) is not changed")
    for n in names:
        folder, _, f = n.partition("/")
        if folder == PODATA_DIR:
            if f.upper() != f"{report}.{version}.JSON".upper() or po is not None:
                raise ParError(f"{n}: the processing option member must be {PODATA_DIR}/{report}.{version}.json")
            try:
                doc = json.loads(z.read(n).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise ParError(f"{n} is not valid JSON: {e}") from None
            po = check_po_doc(doc, report, version)
            continue
        tok = f[:-4].split(".") if f.endswith(".xml") else []
        if folder != "RDASPEC" or len(tok) != 7 or tok[0].upper() != report.upper() or \
                tok[1].upper() != version.upper():
            raise ParError(f"{n}: only RDASPEC records and the PODATA member of version {report}|{version} are "
                           "supported")
        try:
            rec = int(tok[2])
            section = int(tok[3])
        except ValueError:
            raise ParError(f"{n}: record type and section must be numbers") from None
        if rec in (6, 7):
            keys.add((rec, section))
        elif rec == 1:
            keys.add((1,))
        else:
            raise ParError(f"{n}: record type {rec} is not a version override (1 header, 6 sequencing, "
                           "7 data selection)")
    if not keys and po is None:
        raise ParError("the version specs zip holds no version records and no processing option values")
    return {"keys": sorted(keys), "po": po}


def version_spec_keys(specs: bytes, report: str, version: str) -> list[tuple]:
    """Override keys of a version specs zip (see version_zip)."""
    return version_zip(specs, report, version)["keys"]


def podata_text(template: str, ids: list[int], values: dict) -> str:
    """F983051 PODATA text: values in item order, then format 1, template and item ids."""
    return "|".join(values[i] for i in ids) + "\0" + "|".join(["1", template] + [str(i) for i in ids]) + "\0\0"


def check_po_doc(doc, report: str, version: str) -> dict:
    """Checked processing option document {"object", "version", "template", "format", "items": [{"item",
    "name", "value", "set"}], "podata"}: returns {"template", "items": [(item, name, value, set)]}."""
    if not isinstance(doc, dict):
        raise ParError("the processing option member must be a JSON object")
    if str(doc.get("object", "")).upper() != report.upper() or str(doc.get("version", "")).upper() != version.upper():
        raise ParError(f"the processing option member is for {doc.get('object')}|{doc.get('version')}, "
                       f"not {report}|{version}")
    template = str(doc.get("template", "")).strip().upper()
    if not PO_TEMPLATE.fullmatch(template):
        raise ParError("the processing option member needs its template (e.g. T55DEMO1)")
    if str(doc.get("format", "1")) != "1":
        raise ParError(f"processing option format {doc.get('format')!r} is not supported (1)")
    items = doc.get("items")
    if not isinstance(items, list) or not items:
        raise ParError("the processing option member has no items")
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("item"), int) or isinstance(it.get("item"), bool) \
                or not isinstance(it.get("value"), str) or not isinstance(it.get("set"), bool):
            raise ParError(f"processing option item {it!r}: needs item (number), value (text) and set (true/false)")
        if it["item"] in seen:
            raise ParError(f"processing option item {it['item']} is given twice")
        seen.add(it["item"])
        if "|" in it["value"] or "\0" in it["value"]:
            raise ParError(f"processing option item {it['item']}: '|' is not allowed in a value")
        out.append((it["item"], str(it.get("name", "")), it["value"], it["set"]))
    if "podata" in doc:
        want = podata_text(template, [i for i, _, _, _ in out], {i: v for i, _, v, _ in out})
        if doc["podata"] != want:
            raise ParError("the processing option member's podata does not match its items")
    return {"template": template, "items": out}


def decode_podata(text: str, default_ids: list[int]) -> dict:
    """{item: stored value} of a PODATA text; item ids from the text, else default_ids."""
    if not text:
        return {}
    parts = text.split("\0")
    meta = parts[1].split("|") if len(parts) > 1 else []
    try:
        ids = [int(x) for x in meta[2:]] if len(meta) > 2 else list(default_ids)
    except ValueError:
        ids = list(default_ids)
    return dict(zip(ids, parts[0].split("|")))


def merge_podata(po: dict, stored_template: str, stored_text: str) -> tuple[str, dict]:
    """The PODATA text to write: the document's value for every item with set true, the stored value (else the
    document's blank value) for the others. A version without a template gets the document's template; a
    version with another template is refused. Returns (text, {"template", "template_set", "set", "kept"})."""
    template = po["template"]
    current = (stored_template or "").strip().upper()
    if current and current != template:
        raise ParError(f"the version's processing option template is {current}, the specs are for {template}")
    ids = [i for i, _, _, _ in po["items"]]
    stored = decode_podata(stored_text, ids) if current else {}
    values, set_names, kept = {}, [], []
    for i, name, value, is_set in po["items"]:
        if is_set:
            values[i] = value
            set_names.append(name or str(i))
        else:
            values[i] = stored.get(i, value)
            if i in stored:
                kept.append(name or str(i))
    return podata_text(template, ids, values), {"template": template, "template_set": not current,
                                                "set": set_names, "kept": kept}


# -- source and header files ---------------------------------------------------------------------------------------
def par_files(par: bytes, dirs=SOURCE_DIRS) -> dict:
    """{'<dir>/<file>': bytes} of the PAR's files in the given folders (no subfolders)."""
    z = _zip(par, "the PAR")
    out = {}
    for n in z.namelist():
        d, _, base = n.partition("/")
        if d in dirs and base and "/" not in base:
            out[f"{d}/{base}"] = z.read(n)
    return out


def extra_files(obj: str, files_b64: dict | None) -> dict:
    """{'<dir>/<file>': bytes} of the files_b64 argument. A name is '<dir>/<file>' with dir one of source,
    include, source64, include64, or a bare '<OBJECT>.c' / '<OBJECT>.h' (placed in source / include). Values
    are base64 text, or {'b64': ..., 'sha256': ...} to have the hash checked. Only the object's own files."""
    out = {}
    for name, value in (files_b64 or {}).items():
        d, _, base = str(name).replace("\\", "/").rpartition("/")
        if not d:
            d = "source" if base.lower().endswith(".c") else "include"
        if d not in SOURCE_DIRS or not FILE_NAME.fullmatch(base):
            raise ParError(f"files_b64: {name!r} is not a source or header file name (<dir>/<name>.c|.h)")
        if base.rsplit(".", 1)[0].upper() != obj.upper():
            raise ParError(f"files_b64: {name!r} is not a file of {obj}")
        if isinstance(value, dict):
            data = decode_b64(value.get("b64", ""), value.get("sha256"), f"files_b64 {name}")
        else:
            data = decode_b64(value, None, f"files_b64 {name}")
        out[f"{d}/{base}"] = data
    return out


def _existing(folder: Path, base: str) -> Path | None:
    if not folder.is_dir():
        return None
    return next((p for p in folder.iterdir() if p.name.lower() == base.lower()), None)


def place_files(pathcode_dir: Path, files: dict, backup) -> list[dict]:
    """Write source/header files into the path code folder.

    files: {'<dir>/<file>': bytes}. 32-bit folders first; a 64-bit file (source64, include64) that already
    exists is only rewritten when its 32-bit counterpart changed, because the OMW save regenerates the 64-bit
    files. An existing file of other content is passed to backup(label, bytes) first. An existing file keeps
    its name; a new one gets the lower-case name. Returns [{'file', 'bytes'|'unchanged'}].
    """
    out, changed = [], set()
    for name in sorted(files, key=lambda n: n.split("/")[0].endswith("64")):
        d, base = name.split("/", 1)
        data, folder = files[name], pathcode_dir / d
        old_path = _existing(folder, base)
        if old_path is not None:
            old = old_path.read_bytes()
            if old == data or (d.endswith("64") and (d[:-2], base.lower()) not in changed):
                out.append({"file": str(old_path), "unchanged": True})
                continue
            backup(f"{d}_{base}", old)
        changed.add((d, base.lower()))
        folder.mkdir(parents=True, exist_ok=True)
        dst = old_path or folder / base.lower()
        dst.write_bytes(data)
        out.append({"file": str(dst), "bytes": len(data)})
    return out


def place_headers(pathcode_dir: Path, par: bytes, backup) -> list[dict]:
    """A table's or business view's include/ and include64/ headers from the PAR into the path code, so C
    functions that use the object compile. An existing header of other content is backed up first."""
    out = []
    for name, data in sorted(par_files(par, HEADER_DIRS).items()):
        d, base = name.split("/", 1)
        if not base.lower().endswith(".h"):
            continue
        folder = pathcode_dir / d
        old_path = _existing(folder, base)
        if old_path is not None:
            old = old_path.read_bytes()
            if old == data:
                out.append({"file": str(old_path), "unchanged": True})
                continue
            backup(f"{d}_{base}", old)
        folder.mkdir(parents=True, exist_ok=True)
        dst = old_path or folder / base.lower()
        dst.write_bytes(data)
        out.append({"file": str(dst), "bytes": len(data)})
    return out


# -- what the developer must do after the install -------------------------------------------------------------------
def build_need(otype: str, par: bytes) -> dict | None:
    """What has to be compiled in the client after installing this PAR, or None."""
    otype = otype.upper()
    rows = ol_rows(par)["F9860"]
    obj = rows[0].get("SIOBNM", "").strip() if rows else ""
    lang = rows[0].get("SISRCLNG", "").strip().upper() if rows else ""
    if otype == "BSFN":
        kind = "NER" if lang == "NER" else "C business function"
        return {"kind": kind, "object": obj,
                "message": f"build {obj} before calling it (jde_compile, or BusBuild in the client); the install "
                           "loads specs and source only"}
    if otype == "TBLE" and set(spec_counts(par)) & {"GBRLINK", "GBRSPEC"}:
        return {"kind": "table event rules", "object": obj,
                "message": f"build the table event rules of {obj} before testing them (jde_compile, or BusBuild "
                           "in the client)"}
    return None


# -- names ----------------------------------------------------------------------------------------------------------
def default_system_code(name: str) -> str:
    """Product code of an object name: the 2 digits after the type prefix (F56DEMO1 -> 56, GT5800001 -> 58)."""
    m = re.match(r"(?:GT|BV|[A-Z])(\d{2})", name.upper())
    if not m:
        raise ParError(f"{name}: no system code after the type prefix")
    return m.group(1)
