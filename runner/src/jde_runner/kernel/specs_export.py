"""An object's specs from a path code's central objects spec tables, in PAR layout, and the checked-in PAR of the
OMW repository (F98780R). Read-only.

Spec tables by object type (F9860 FUNO; GT is exported as DSTR, NER as BSFN):

  UBE   F98761 RDA specs    -> RDASPEC/<OBNM>.<VERS>.<RCRDTP>.<GNCID1>.<GNCID2>.<WEVENT>.<GNCID3>.xml
        F98760 RDA text     -> RDATEXT/<OBNM>.<VERS>.<TEXTID>.<LNGP padded to 2>.xml
        F98743 DS template  -> DSTMPL/<OBNM>.xml
  APPL  F98751 FDA specs    -> FDASPEC/<OBNM>.<RCRDTP>.<FMNM>.<GNCID2>.<WEVENT>.<GNCID3>.xml
        F98750 FDA text     -> FDATEXT/<OBNM>.<TEXTID>.<LNGP padded to 2>.xml
        F98752 / F98753     -> SVRHDR/<OBNM>.xml, SVRDTL/<OBNM>.<FMNM>.xml; F98743 form DS -> DSTMPL/<form>.xml
  TBLE  F98710/11/12/13     -> DDTABL/<t>.xml, DDCLMN/<t>.<dd>.xml, DDKEYH/<t>.<n>.xml, DDKEYD/<t>.<n>.<dd>.xml
  BSVW  F98720              -> BUSVIEW/<OBNM>.xml
  BSFN  F98762              -> BUSFUNC/<function>.xml
  DSTR  F98743, F98306      -> DSTMPL/<OBNM>.xml, POTEXT/<OBNM>.<POTP>.<ITNUM>.<SQNUM>.<LNGP>.xml
  all   F98740 ER links     -> GBRLINK/<PRDTYP>.<OBNM>.<VERS>.<FMNM>.<CTRLID>.<WEVENT>.xml
        F98741 ER specs     -> GBRSPEC/<EVSK>.xml (zip entry comment = EVSEQ)

BLOB columns hold raw-deflate compressed XML; it is written as stored. Tables without a BLOB (TBLE, POTEXT) are
written as <table name=..><row><col name=PREFIX+ALIAS>..</col></row></table>, without internal ids and audit
columns. The PAR has specs.zip, export.json and a minimal manifest.xml (object id and type); for BSFN/NER the
checked-in .c/.h files are added next to specs.zip (source/, include/, source64/, include64/). It is meant for
reading and comparing, not for importing into OMW.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
import zlib
from xml.sax.saxutils import escape

from .base import KernelError

TYPES = ("UBE", "APPL", "TBLE", "BSVW", "BSFN", "DSTR")
ROW_SKIP = {"TBID", "DDID", "JDEVERS", "MRGMOD", "MRGOPT", "FFU1", "FFU2", "CRTU", "UPMJ", "TDAY"}
ROW_PREFIX = {"F98710": "TH", "F98711": "TD", "F98712": "TP", "F98713": "TL", "F98306": "PT"}
SOURCE_DIRS = ("source", "include", "source64", "include64")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)        # fixed entry time: the same specs give the same PAR bytes
NAME = re.compile(r"[A-Z0-9_]{1,10}")
PATHCODE = re.compile(r"[A-Za-z0-9]{1,10}")


class ExportError(KernelError):
    """The object has no specs in the data source, or the request cannot be served."""


def inflate(data: bytes) -> bytes:
    """Spec BLOB content: raw deflate, a zlib stream, or plain XML."""
    if not data:
        return b""
    try:
        return zlib.decompress(data, -15)
    except zlib.error:
        if data.lstrip().startswith(b"<"):
            return data
        try:
            return zlib.decompress(data)
        except zlib.error:
            return b""


def row_xml(table: str, rec: dict) -> bytes:
    """A spec row as OMW writes the spec tables that have no BLOB."""
    pfx = ROW_PREFIX[table]
    cols = "".join(f'<col name="{pfx}{k}">{escape(str(v)).replace(chr(13), "&#13;")}</col>'
                   for k, v in rec.items() if k not in ROW_SKIP)
    return f"<?xml version='1.0' encoding='UTF-8'?><table name=\"{table}\"><row>{cols}</row></table>".encode("utf-8")


def export_type(funo: str) -> str | None:
    """F9860 FUNO mapped onto the export types (GT -> DSTR, NER -> BSFN)."""
    f = (funo or "").strip().upper()
    return {"GT": "DSTR", "NER": "BSFN"}.get(f, f) or None


def export(tables, obj: str, ds: str, otype: str, versions: bool = False, ner_keys: set[str] | None = None):
    """({specs.zip member: (xml bytes, zip comment)}, warnings). tables is a 'tables' port; ner_keys are the
    F9862 EVSK values of a BSFN/NER object (one GBRSPEC per NER function)."""
    if otype not in TYPES:
        raise ExportError(f"{obj}: type {otype} is not supported (supported: {', '.join(TYPES)})")
    files: dict[str, tuple[bytes, bytes]] = {}
    warnings: list[str] = []

    def rows(table, **where):
        return tables.rows(table, ds, where)

    def blob(rec, alias):
        return inflate(rec.get(alias) or b"")

    def put(name, data, comment=b""):
        if name in files:
            warnings.append(f"duplicate {name} (kept the first)")
            return
        files[name] = (data, comment)

    sel = {"OBNM": obj}
    if otype == "UBE":
        if not versions:
            sel["VERS"] = "+"
        for r in rows("F98761", **sel):
            put(f"RDASPEC/{obj}.{r['VERS']}.{r['RCRDTP']}.{r['GNCID1']}.{r['GNCID2']}.{r['WEVENT']}.{r['GNCID3']}.xml",
                blob(r, "RDABLOB"))
        for r in rows("F98760", **sel):
            put(f"RDATEXT/{obj}.{r['VERS']}.{r['TEXTID']}.{r['LNGP']:<2}.xml", blob(r, "RDABLOB"))
        for r in rows("F98743", OBNM=obj):
            put(f"DSTMPL/{obj}.xml", blob(r, "ERBLOB"))
    elif otype == "APPL":
        forms = set()
        for r in rows("F98751", OBNM=obj):
            put(f"FDASPEC/{obj}.{r['RCRDTP']}.{r['FMNM']}.{r['GNCID2']}.{r['WEVENT']}.{r['GNCID3']}.xml",
                blob(r, "FDABLOB"))
            if r["FMNM"]:
                forms.add(r["FMNM"])
        for r in rows("F98750", OBNM=obj):
            put(f"FDATEXT/{obj}.{r['TEXTID']}.{r['LNGP']:<2}.xml", blob(r, "FDABLOB"))
        for r in rows("F98752", OBNM=obj):
            put(f"SVRHDR/{obj}.xml", blob(r, "FDABLOB"))
        for r in rows("F98753", OBNM=obj):
            put(f"SVRDTL/{obj}.{r['FMNM']}.xml", blob(r, "FDABLOB"))
        for form in sorted(forms):
            for r in rows("F98743", OBNM=form):
                put(f"DSTMPL/{form}.xml", blob(r, "ERBLOB"))
    elif otype == "TBLE":
        for r in rows("F98710", OBNM=obj):
            put(f"DDTABL/{obj}.xml", row_xml("F98710", r))
        for r in rows("F98711", OBNM=obj):
            put(f"DDCLMN/{obj}.{r['OBND']}.xml", row_xml("F98711", r))
        for r in rows("F98712", OBNM=obj):
            put(f"DDKEYH/{obj}.{r['INID']}.xml", row_xml("F98712", r))
        for r in rows("F98713", OBNM=obj):
            put(f"DDKEYD/{obj}.{r['INID']}.{r['OBND']}.xml", row_xml("F98713", r))
    elif otype == "BSVW":
        for r in rows("F98720", OBNM=obj):
            put(f"BUSVIEW/{obj}.xml", blob(r, "BVBLOB"))
    elif otype == "BSFN":
        for r in rows("F98762", OBNM=obj):
            put(f"BUSFUNC/{r['FNNM']}.xml", blob(r, "RDABLOB"))
    elif otype == "DSTR":
        for r in rows("F98743", OBNM=obj):
            put(f"DSTMPL/{obj}.xml", blob(r, "ERBLOB"))
        for r in rows("F98306", OBNM=obj):
            put(f"POTEXT/{obj}.{r['POTP']}.{r['ITNUM']}.{r['SQNUM']}.{r['LNGP']}.xml", row_xml("F98306", r))
    if not files:
        raise ExportError(f"{obj}: no {otype} specs in {ds!r} (wrong type, or never checked in to this path code)")
    links = rows("F98740", **sel)
    for r in links:
        put(f"GBRLINK/{r['PRDTYP']}.{obj}.{r['VERS']}.{r['FMNM']}.{r['CTRLID']}.{r['WEVENT']}.xml",
            blob(r, "ERBLOB"))
    keys = {r["EVSK"] for r in links if str(r.get("EVSK", "")).strip()}
    if otype == "BSFN":
        keys |= {k for k in (ner_keys or set()) if k.strip()}
    for key in sorted(keys):
        ers = rows("F98741", EVSK=key)
        if not ers:
            warnings.append(f"GBRSPEC {key}: linked but not found in F98741")
        for r in ers:
            put(f"GBRSPEC/{key}.xml", blob(r, "ERBLOB"), str(r["EVSEQ"]).encode())
    return files, warnings


def specs_zip(files: dict) -> bytes:
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            data, comment = files[name]
            zi = zipfile.ZipInfo(name, ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.comment = comment
            z.writestr(zi, data)
    return inner.getvalue()


def write_par(files: dict, info: dict, extra: dict | None = None) -> bytes:
    """The PAR bytes: specs.zip, the extra outer entries (BSFN source), export.json and manifest.xml."""
    out = io.BytesIO()

    def add(z, name, data):
        zi = zipfile.ZipInfo(name, ZIP_TIME)
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, data)

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        add(z, "specs.zip", specs_zip(files))
        for name in sorted(extra or {}):
            add(z, name, extra[name])
        add(z, "export.json", json.dumps(info, indent=1, sort_keys=True))
        add(z, "manifest.xml", (f"<?xml version='1.0' encoding='UTF-16' ?><manifest><omw><omwObject "
                                f"id='{escape(info['object'])}' type='{escape(info.get('type', 'UBE'))}'/></omw>"
                                "</manifest>\n").encode("utf-16"))
    return out.getvalue()


def central_par(tables, obj: str, ds: str, release: str):
    """The object's PAR in the OMW repository (F98780R OMRBLOB) of a central objects data source, as the last
    check-in wrote it. Returns (par bytes, {"user", "updated"}) or (None, None)."""
    rows = [r for r in tables.rows("F98780R", ds, {"OMWOBJID": obj})
            if str(r.get("RLS", "")).strip() == release and not str(r.get("JDEVERS", "")).strip()]
    if not rows or not rows[0].get("OMRBLOB"):
        return None, None
    return rows[0]["OMRBLOB"], {"user": str(rows[0].get("USER", "")).strip(),
                                "updated": str(rows[0].get("UTIME", "")).strip()}


def safe_entry(name: str) -> str | None:
    """A zip entry name as a relative path without .. or drive parts (None: skip it)."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    return "/".join(parts)


def par_entries(par: bytes) -> dict[str, bytes]:
    """{entry: bytes} of a PAR (outer zip); unsafe names are left out."""
    try:
        with zipfile.ZipFile(io.BytesIO(par)) as z:
            return {safe_entry(n): z.read(n) for n in z.namelist() if not n.endswith("/") and safe_entry(n)}
    except zipfile.BadZipFile:
        raise ExportError("the repository PAR is not a zip file") from None


def source_entries(par: bytes) -> dict[str, bytes]:
    """The source/include entries of a repository PAR (.c/.h of a BSFN or NER)."""
    return {n: b for n, b in par_entries(par).items() if n.split("/")[0] in SOURCE_DIRS}


def inner_names(par: bytes) -> list[str]:
    """The outer entries of a PAR, with the members of specs.zip listed as specs.zip/<member>."""
    out = []
    for name, data in sorted(par_entries(par).items()):
        out.append(name)
        if name == "specs.zip":
            try:
                out += [f"specs.zip/{n}" for n in sorted(par_entries(data))]
            except ExportError:
                pass
    return out


def bsfn_source(tables, obj: str, ds: str, release: str):
    """(source/include entries, note) of a BSFN/NER from the repository PAR of ds."""
    par, meta = central_par(tables, obj, ds, release)
    if par is None:
        return {}, {"note": f"no repository PAR (F98780R) for {obj}/{release} in {ds}: .c/.h not included"}
    extra = source_entries(par)
    return extra, {"files": sorted(extra), "repository_user": meta["user"], "repository_updated": meta["updated"]}


def central_datasource(pathcode: str, pattern: str = "Central Objects - {pathcode}") -> str:
    if not PATHCODE.fullmatch(pathcode or ""):
        raise ExportError(f"bad path code {pathcode!r}")
    return pattern.replace("{pathcode}", pathcode.upper())
