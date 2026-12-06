"""PAR container: read and write OMW object archives.

A PAR is a zip with
  manifest.xml           UTF-16 (BOM + UTF-16LE): object id, type, description, file list
  F9860.xml, F9861.xml   object librarian rows (F9860 values are fixed width, space padded)
  F9862.xml, F9863.xml   business function rows (BSFN / NER only)
  specs.zip              a zip with one XML file per spec record (RDASPEC/, GBRSPEC/, DSTMPL/, ...)
  include/ include64/ source/ source64/   C headers and source (tables, views, C business functions)

Every GBRSPEC/<guid>.xml entry of specs.zip carries a zip entry comment with its event rule record count (the
number of children of <GBRSPEC>); OMW refuses the event rules without it.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from .errors import ParError

# --- spec XML ---------------------------------------------------------------------------------------------------
NS_URI = "http://peoplesoft.com/e1/metadata/v1.0"
ET_URI = "http://peoplesoft.com/e1/metadata/v1.0/erptypes"
NS = "{" + NS_URI + "}"
ET_NS = "{" + ET_URI + "}"
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
NS_ATTRS = f'xmlns="{NS_URI}" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:et="{ET_URI}"'
ROW_DECL = "<?xml version='1.0' encoding='UTF-8'?>"
GBR_HEAD = '<GBREvent/><GBROPTIONS dwGBROPT_HTMLPOST="false" dwGBROPT_REPEAT="false" bDisable="false"/>'


def qa(value: object) -> str:
    """Double-quoted XML attribute value."""
    return '"' + escape(str(value), {'"': "&quot;"}) + '"'


def attrs(pairs: list[tuple[str, object]]) -> str:
    """name="value" pairs in the given order; None values are left out."""
    return " ".join(f"{k}={qa(v)}" for k, v in pairs if v is not None)


def local(tag: str) -> str:
    """Tag without namespace."""
    return tag.rsplit("}", 1)[-1]


def parse_xml(data: bytes | str) -> ET.Element:
    return ET.fromstring(data.encode("utf-8") if isinstance(data, str) else data)


def er_line_count(gbrspec_xml: bytes | str) -> bytes:
    """Zip entry comment of a GBRSPEC file: the number of children of <GBRSPEC>."""
    return str(len(parse_xml(gbrspec_xml))).encode()


# --- object librarian rows --------------------------------------------------------------------------------------
def julian(d: dt.date) -> str:
    """JDE Julian date CYYDDD."""
    return f"{(d.year - 1900) // 100}{d.year % 100:02d}{d.timetuple().tm_yday:03d}"


def set_col(xml: str, col: str, value: str) -> str:
    """Replace <col name="X">...</col>; a value that was padded keeps its width."""
    pat = re.compile(rf'(<col name="{col}">)([^<]*)(</col>)')
    m = pat.search(xml)
    if not m:
        raise KeyError(col)
    old = m.group(2)
    padded = len(old) > len(old.rstrip())
    if padded and len(value) > len(old):
        raise ValueError(f"{col}: '{value}' is longer than the field width {len(old)}")
    new = escape(value.ljust(len(old)) if padded else value)
    return xml[: m.start(2)] + new + xml[m.end(2):]


def get_col(xml: str, col: str) -> str:
    m = re.search(rf'<col name="{col}">([^<]*)</col>', xml)
    return m.group(1).strip() if m else ""


# F9860 columns and their padded empty values; per object type a few values differ (f9860_template)
_F9860_COLS = [
    ("SIOBNM", " " * 10), ("SIMD", " " * 60), ("SISY", " " * 4), ("SISYR", " " * 4), ("SIFUNO", "UBE "),
    ("SIFUNU", "161"), ("SIPFX", "  "), ("SISRCLNG", "   "), ("SIANSIF", " "), ("SICATO", " " * 4),
    ("SICLDF", " "), ("SICPYD", "N"), ("SIOMIT", " "), ("SIOPDF", "N"), ("SIAPPLID", "0"), ("SICURTYP", "  "),
    ("SIBFLOCN", " "), ("SIGBOPTN", " "), ("SIGTFILE", " " * 10), ("SIGTTYPE", " " * 10), ("SIGTFFU1", " " * 10),
    ("SIJDETEXT", " "), ("SIPROPID", "0"), ("SIMID1", " " * 10), ("SIBASE", " " * 10), ("SIPARDLL", " " * 10),
    ("SIPAROBN", " " * 10), ("SIPKGCOL", " " * 4), ("SIOLCD01", " " * 4), ("SIOLCD02", " " * 4),
    ("SIOLCD03", " " * 4), ("SIOLCD04", " " * 4), ("SIOLCD05", " " * 4), ("SIPID", "P98220"), ("SIUSER", ""),
    ("SIJOBN", ""), ("SIUPMJ", "0"), ("SIUPMT", "0")]
_F9860_TYPES = {
    "UBE": {"SIOLCD03": "C   "},
    "TBLE": {"SIFUNO": "TBLE", "SIFUNU": "2  ", "SISRCLNG": "C  ", "SIGTFFU1": "1         ",
             "SIPARDLL": "JDBTRIG   "},
    "BSVW": {"SIFUNO": "BSVW", "SIFUNU": "300", "SISRCLNG": "C  ", "SIBFLOCN": "0", "SIGBOPTN": "N",
             "SIGTFFU1": "1         "},
    "DSTR": {"SIFUNO": "DSTR", "SIFUNU": "360", "SISRCLNG": "C  ", "SIOLCD04": "2   "},
    "BSFN": {"SIFUNO": "BSFN", "SIFUNU": "   ", "SISRCLNG": "C  ", "SIBFLOCN": "2", "SIGTFFU1": "1         "},
}


def f9860_template(kind: str) -> str:
    """Empty F9860 row of an object type (UBE, TBLE, BSVW, DSTR, BSFN) with its fixed values."""
    over = _F9860_TYPES[kind]
    cols = "".join(f'<col name="{c}">{over.get(c, v)}</col>' for c, v in _F9860_COLS)
    return f"{ROW_DECL}<table name=\"F9860\"><row>{cols}</row></table>"


F9861_TEMPLATE = (
    f"{ROW_DECL}<table name=\"F9861\"><row>"
    '<col name="SIOBNM"></col><col name="SIMKEY"></col><col name="SIENHV"></col><col name="SIUSER"></col>'
    '<col name="SIDM"></col><col name="SIJDEVERS">E920</col><col name="SIMSAR">0</col><col name="SISTCE">3</col>'
    '<col name="SIDVP"></col><col name="SIMRGMOD">C</col><col name="SIMRGOPT">2</col><col name="SIRLS"></col>'
    '<col name="SIPATHCD"></col><col name="SIMODCMT"></col><col name="SIPID">P98220</col><col name="SIJOBN"></col>'
    '<col name="SIUPMJ"></col><col name="SIUPMT"></col></row></table>'
)


@dataclass
class Stamp:
    """Who and when, written into the object librarian rows and the zip entries."""
    now: dt.datetime
    user: str = ""
    workstation: str = ""
    project: str = ""

    @property
    def jd(self) -> str:
        return julian(self.now.date())

    @property
    def tm(self) -> str:
        return self.now.strftime("%H%M%S")

    @property
    def zip_time(self) -> tuple:
        return self.now.timetuple()[:6]


def clock() -> dt.datetime:
    """Current time (tests replace it for reproducible output)."""
    return dt.datetime.now().replace(microsecond=0)


def stamp_from(defn: dict) -> Stamp:
    """Stamp from the optional definition keys user, workstation, project."""
    user = str(defn.get("user") or "").upper()[:10]
    return Stamp(clock(), user, str(defn.get("workstation") or "").upper()[:10],
                 str(defn.get("project") or user)[:30])


def f9860_row(kind: str, obj: str, desc: str, sy: str, st: Stamp, extra: tuple = ()) -> str:
    x = f9860_template(kind)
    for c, v in (("SIOBNM", obj), ("SIMD", desc), ("SISY", sy), ("SISYR", sy), *extra, ("SIUSER", st.user),
                 ("SIJOBN", st.workstation), ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        x = set_col(x, c, v)
    return x


def f9861_row(obj: str, st: Stamp) -> str:
    x = F9861_TEMPLATE
    for c, v in (("SIOBNM", obj), ("SIUSER", st.user), ("SIDM", st.jd), ("SIMODCMT", st.project),
                 ("SIJOBN", st.workstation), ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        x = set_col(x, c, v)
    return x


def manifest_xml(otype: str, obj: str, desc: str, files: list[str], name: str | None = None,
                 newline: bool = True, release: str = "E920") -> bytes:
    """manifest.xml as OMW writes it (UTF-16 with BOM). files use backslashes (include\\F55DEMO1.h)."""
    d = escape(desc, {"'": "&apos;"})
    par_name = f"{otype}_{obj}_60_99.par"
    lst = "".join(f"<file filename='{f}' id='{f}'/>" for f in files)
    text = (f"<?xml version='1.0' encoding='UTF-16' ?><manifest aggregate='' description='{d}' "
            f"documentation='' hosttype='99' hosttypedescription='' name='{name or f'{otype}_{obj}_'}' "
            f"release='{release}' sar='' type='60' typedescription=''><filelist>{lst}</filelist>"
            f"<omw><omwObject description='{d}' file='{par_name}' id='{obj}' type='{otype}'/></omw></manifest>"
            + ("\n" if newline else ""))
    return text.encode("utf-16")


def par_file_name(otype: str, obj: str) -> str:
    return f"{otype}_{obj}_60_99.par"


# --- zip writing ------------------------------------------------------------------------------------------------
@dataclass
class Entry:
    """One zip member: name, bytes, entry date and comment."""
    name: str
    data: bytes
    date_time: tuple | None = None
    comment: bytes = b""


def zip_bytes(entries: list[Entry], default_time: tuple | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zo:
        for e in entries:
            zi = zipfile.ZipInfo(e.name, date_time=e.date_time or default_time or clock().timetuple()[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.comment = e.comment
            zo.writestr(zi, e.data)
    return buf.getvalue()


def specs_zip(files: list[tuple[str, str | bytes]], when: tuple) -> bytes:
    """specs.zip from (name, xml) in the given order; GBRSPEC entries get their record count comment."""
    entries = []
    for n, x in files:
        data = x.encode("utf-8") if isinstance(x, str) else x
        entries.append(Entry(n, data, when, er_line_count(data) if n.startswith("GBRSPEC/") else b""))
    return zip_bytes(entries)


# --- reading ----------------------------------------------------------------------------------------------------
@dataclass
class Par:
    """A PAR read into memory. members: outer entries in order (specs.zip included as bytes);
    specs: specs.zip entries in order (name -> bytes); spec_info: name -> (date_time, comment)."""
    members: dict = field(default_factory=dict)
    member_info: dict = field(default_factory=dict)
    specs: dict = field(default_factory=dict)
    spec_info: dict = field(default_factory=dict)
    manifest: str = ""
    object: str = ""
    type: str = ""
    description: str = ""

    def text(self, member: str) -> str:
        return self.members[member].decode("utf-8", "replace")

    def spec_text(self, name: str) -> str:
        return self.specs[name].decode("utf-8")

    def spec_names(self, folder: str) -> list[str]:
        return [n for n in self.specs if n.startswith(folder + "/")]

    def roots(self, folder: str | None = None) -> dict:
        """{spec name: parsed root} of the XML specs (of one folder); unparsable files are left out."""
        out = {}
        for n, d in self.specs.items():
            if (folder is None or n.startswith(folder + "/")) and n.lower().endswith(".xml"):
                try:
                    out[n] = ET.fromstring(d)
                except ET.ParseError:
                    pass
        return out

    def rebuild(self, specs: list[Entry] | None = None, members: dict | None = None) -> bytes:
        """The PAR with replaced specs.zip entries and/or outer members; member order and the unchanged
        entries' bytes are kept."""
        new = dict(self.members)
        if specs is not None:
            new["specs.zip"] = zip_bytes(specs)
        new.update(members or {})
        entries = [Entry(n, new[n], self.member_info.get(n, (None, b""))[0]) for n in new]
        return zip_bytes(entries)


def decode_manifest(raw: bytes) -> str:
    for enc in ("utf-16", "utf-8"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "<" in text:
            return text
    return ""


def manifest_object(manifest: str) -> tuple[str, str, str]:
    """(object id, OMW type, description) of the manifest's omwObject."""
    m = re.search(r"<omwObject\b([^>]*)>", manifest)
    if not m:
        return "", "", ""
    a = dict(re.findall(r"(\w+)='([^']*)'", m.group(1)) + re.findall(r'(\w+)="([^"]*)"', m.group(1)))
    unq = lambda s: s.replace("&apos;", "'").replace("&quot;", '"').replace("&lt;", "<").replace(  # noqa: E731
        "&gt;", ">").replace("&amp;", "&")
    return a.get("id", ""), a.get("type", ""), unq(a.get("description", ""))


def safe_name(name: str) -> str | None:
    """Entry name as a relative path with forward slashes, or None for names with .. or drive parts."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    return "/".join(parts)


def read(data: bytes) -> Par:
    """Read a PAR (OMW export, generator output or spec export)."""
    try:
        outer = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ParError(f"not a zip file: {e}") from None
    p = Par()
    for info in outer.infolist():
        if info.filename.endswith("/"):
            continue
        p.members[info.filename] = outer.read(info)
        p.member_info[info.filename] = (info.date_time, info.comment)
    spec_member = next((n for n in p.members if n.lower() == "specs.zip"), None)
    if spec_member is not None:
        try:
            inner = zipfile.ZipFile(io.BytesIO(p.members[spec_member]))
        except zipfile.BadZipFile as e:
            raise ParError(f"specs.zip is not a zip file: {e}") from None
        for info in inner.infolist():
            if info.filename.endswith("/"):
                continue
            n = safe_name(info.filename)
            if n is None:
                continue
            p.specs[n] = inner.read(info)
            p.spec_info[n] = (info.date_time, info.comment)
    if "manifest.xml" in p.members:
        p.manifest = decode_manifest(p.members["manifest.xml"])
        p.object, p.type, p.description = manifest_object(p.manifest)
    return p


def spec_entries(p: Par, files: dict[str, bytes], changed: set[str], order: list[str], when: tuple) -> list[Entry]:
    """specs.zip entries of a changed PAR: unchanged files keep bytes, date and comment; changed and new files
    get the new date, GBRSPEC files their record count."""
    out = []
    for n in order:
        old = p.spec_info.get(n)
        fresh = n in changed or old is None
        data = files[n]
        comment = er_line_count(data) if n.startswith("GBRSPEC/") else (old[1] if old else b"")
        out.append(Entry(n, data, when if fresh else old[0], comment))
    return out
