"""Copy an interactive application to a new name ("appl_clone").

The application, its forms and subforms (W / S + the new name without its P + the old suffix, or an explicit map),
their data structures, every attribute and event rule text naming them, the spec file names and the F9865 rows
are renamed; every event rule spec gets a new key, so restoring the copy cannot overwrite the source's event rules.
Calls to other applications, the processing option template and the texts are kept.
"""
from __future__ import annotations

import re
import uuid
from xml.sax.saxutils import escape

from .. import api
from .. import lookup
from ..errors import BuildError
from ..par import Entry, er_line_count, get_col, set_col, stamp_from, zip_bytes
from . import common

GUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# attributes whose text holds the names besides attributes equal to a name: data structure short names
# ("FI W55DEMO1A", "SI S55DEMO1A") and event rule texts (audit program id literals, criteria descriptions)
NAME_TEXT_ATTRS = ("ShortTemplateName", "textString", "summary_text", "lpszCritDesc")

HELP = """Kind "appl_clone": copy an interactive application PAR to a new application name.

Renamed: the application, its forms and subforms (W/S + the new name without P + the old suffix, e.g. W55DEMO1A
-> W55DEMO2A), their data structures, every attribute naming them (forms, subform proxies, interconnects, event
rule links, Call Form to its own forms), names inside data structure short names and event rule texts, string
literals equal to a renamed name (e.g. a program id "P55DEMO1"), spec file names and the F9865 form rows.
Every event rule spec gets a new key. Not renamed: calls to other applications, the processing option template
and the texts (except "title").

Definition:
  "source_par_b64"  the source application's PAR as base64 (OMW save or repository PAR with F9860.xml)
  "name"            the new name, e.g. P55DEMO2
  "description"     new description (default: the source's; max 60)
  "title"           replaces the texts equal to the source's description
  "forms"           {"W0101A": "W55DEMO2A"} new names of forms that are not named after the application
  "system_code"     default "55"
Example:
  {"source_par_b64": "...", "name": "P55DEMO2", "description": "Demo Rows copy",
   "forms": {"W55OTHERA": "W55DEMO2Z"}}
"""


@api.register("appl_clone", "copy an application to a new name: source_par_b64, name, description, title, "
                            "forms {old: new}", HELP)
def clone(defn: dict, specs) -> api.BuildResult:
    p = common.source_par(defn)
    if p.type != "APPL":
        raise BuildError(f"source_par_b64 is a {p.type or 'unknown'} PAR; appl_clone copies applications (APPL)")
    if "F9860.xml" not in p.members or "F9861.xml" not in p.members:
        raise BuildError("source_par_b64: clone an OMW save or repository PAR (with F9860.xml / F9861.xml)")
    new = lookup.check_name("appl", defn.get("name"), "P55DEMO2")
    old = p.object
    if new == old:
        raise BuildError("the new name equals the source's name")
    f9860 = p.text("F9860.xml")
    old_desc = get_col(f9860, "SIMD")
    desc = str(defn.get("description") or old_desc)
    if len(desc) > 60:
        raise BuildError("description max 60 characters")
    title = defn.get("title")
    form_map = {str(k).upper(): str(v).upper() for k, v in (defn.get("forms") or {}).items()}

    names = list(p.specs)
    texts = {n: p.specs[n].decode("utf-8") for n in names}
    own_forms = sorted({f for t in texts.values() for f in re.findall(r'\bFormName="(\w+)"', t)})
    if set(form_map) - set(own_forms):
        raise BuildError(f"forms: {', '.join(sorted(set(form_map) - set(own_forms)))} not a form of {old} "
                         f"(forms: {', '.join(own_forms)})")
    fmap = {}
    for f in own_forms:
        m = re.fullmatch(rf"([A-Z])({re.escape(old[1:])})(\w*)", f)
        if f not in form_map and not m:
            raise BuildError(f"form {f} is not named after {old}: give its new name in \"forms\"")
        fmap[f] = form_map[f] if f in form_map else m.group(1) + new[1:] + m.group(3)
        if not re.fullmatch(r"[WS][0-9A-Z]{1,9}", fmap[f]) or fmap[f][0] != f[0]:
            raise BuildError(f"new form name {fmap[f]} for {f}: {f[0]} + up to 9 characters (form names are at "
                             "most 10 characters)")
    if len(set(fmap.values())) != len(fmap):
        raise BuildError(f"form names collide: {fmap}")
    ren = {old: new, **fmap}
    guid_map = {g: str(uuid.uuid4()) for g in sorted({g for n in names for g in GUID_RE.findall(n)})}
    tok = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, sorted(ren, key=len, reverse=True))) + r")(?!\w)")
    literals = 0
    warnings = []

    def attr(m: re.Match) -> str:
        k, v = m.group(1), m.group(2)
        if v in ren:
            return f'{k}="{ren[v]}"'
        return f'{k}="{tok.sub(lambda t: ren[t.group(1)], v)}"' if k in NAME_TEXT_ATTRS else m.group(0)

    def lit(m: re.Match) -> str:
        nonlocal literals
        literals += m.group(1) in ren
        return f"<LiteralString>{ren.get(m.group(1), m.group(1))}</LiteralString>"

    out_files: list[tuple[str, str, str]] = []
    title_hits = 0
    for n in names:
        t = re.sub(r'(\w+)="([^"]*)"', attr, texts[n])
        t = re.sub(r"<LiteralString>([^<]*)</LiteralString>", lit, t)
        for g_old, g_new in guid_map.items():
            t = t.replace(g_old, g_new)
        if title and n.startswith("FDATEXT/") and f">{escape(old_desc)}</FDAText>" in t:
            t = t.replace(f">{escape(old_desc)}</FDAText>", f">{escape(str(title))}</FDAText>")
            title_hits += 1
        d, f = n.rsplit("/", 1)
        nn = f"{d}/{'.'.join(ren.get(x, guid_map.get(x, x)) for x in f.split('.'))}"
        left = [o for o in ren if re.search(rf"(?<!\w){re.escape(o)}(?!\w)", t)]
        if left and not n.startswith("FDATEXT/"):
            warnings.append(f"{', '.join(left)} still in {nn}")
        out_files.append((n, nn, t))

    entries = []
    for n, nn, t in out_files:
        data = t.encode("utf-8")
        info = p.spec_info[n]
        entries.append(Entry(nn, data, info[0], er_line_count(data) if nn.startswith("GBRSPEC/") else info[1]))
    st = stamp_from(defn)
    sy = common.system_code(defn)
    for c, v in (("SIOBNM", new), ("SIMD", desc), ("SISY", sy), ("SISYR", sy), ("SIAPPLID", "0"),
                 ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        f9860 = set_col(f9860, c, v)
    f9861 = p.text("F9861.xml")
    for c, v in (("SIOBNM", new), ("SIDM", st.jd), ("SIUPMJ", st.jd), ("SIUPMT", st.tm)):
        f9861 = set_col(f9861, c, v)
    members = {"specs.zip": zip_bytes(entries), "F9860.xml": f9860.encode("utf-8"),
               "F9861.xml": f9861.encode("utf-8")}
    if "F9865.xml" in p.members:
        rows = []
        for row in re.findall(r"<row>.*?</row>", p.text("F9865.xml"), re.S):
            row = set_col(row, "SWFMNM", fmap.get(get_col(row, "SWFMNM"), get_col(row, "SWFMNM")))
            for c, v in (("SWOBNM", new), ("SWSY", sy.ljust(4)), ("SWHFNAME", sy.ljust(4)), ("SWUPMJ", st.jd),
                         ("SWUPMT", st.tm)):
                row = set_col(row, c, v)
            rows.append(row)
        members["F9865.xml"] = ("<?xml version='1.0' encoding='UTF-8'?><table name=\"F9865\">" + "".join(rows)
                                + "</table>").encode("utf-8")
    q = lambda s: escape(s, {"'": "&apos;"})  # noqa: E731
    manifest = re.sub(rf"name='APPL_{re.escape(old)}(_?)'", rf"name='APPL_{new}\1'", p.manifest)
    manifest = manifest.replace(f"file='APPL_{old}_60_99.par'", f"file='APPL_{new}_60_99.par'").replace(
        f"id='{old}'", f"id='{new}'").replace(f"description='{q(old_desc)}'", f"description='{q(desc)}'")
    if re.search(rf"(?:id='|APPL_){re.escape(old)}\b", manifest):
        raise BuildError("the manifest still names the source application")
    members["manifest.xml"] = manifest.encode("utf-16")
    par = zip_bytes([Entry(n, members.get(n, p.members[n]), st.zip_time) for n in p.members])
    return api.BuildResult("appl_clone", new, "APPL", par, warnings=warnings, summary=[
        f"{old} -> {new}: forms {', '.join(f'{a}->{b}' for a, b in fmap.items())}; {len(names)} spec files, "
        f"{len(guid_map)} new event rule keys, {literals} string literals renamed, title texts replaced: "
        f"{title_hits}"])
