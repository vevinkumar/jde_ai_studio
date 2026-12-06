"""C business function (BSFN) generator: .c / .h source in the layout of the OMW source templates, BUSFUNC specs
and the F9860 / F9861 / F9862 / F9863 rows, as OMW exports a C business function. The developer compiles it with
BusBuild after the restore.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from .. import api
from .. import lookup
from ..errors import BuildError
from ..par import NS_ATTRS, ROW_DECL, XML_DECL, Entry, attrs, f9860_row, f9861_row, manifest_xml, stamp_from, \
    zip_bytes
from . import common, dstr

F9862_ROW = (
    '<row><col name="SIOBNM">{obnm}</col><col name="SIFCTNM">{fctnm}</col><col name="SIMD">{md}</col>'
    '<col name="SIEVDSC1">0</col><col name="SIFCTNID">0</col><col name="SIDSTMPLID">0</col>'
    '<col name="SIJDEVERS">          </col><col name="SIMRGMOD"> </col><col name="SIMRGOPT"> </col>'
    '<col name="SIBUF1">   </col><col name="SIBUF2">   </col><col name="SIBUF3">3  </col><col name="SIBUF4">   </col>'
    '<col name="SIBUF5">   </col><col name="SIPID">0         </col><col name="SIUSER">{user}</col>'
    '<col name="SIJOBN">{jobn}</col><col name="SIUPMJ">{upmj}</col><col name="SIUPMT">{upmt}</col>'
    '<col name="SIDSTNM">{dstnm}</col><col name="SIEVSK">{evsk}</col></row>'
)
STAR = "*" * 77
COPYRIGHT_H = [
    " * Copyright (c) J.D. Edwards World Source Company, 1996", " *",
    " * This unpublished material is proprietary to J.D. Edwards World Source ",
    " * Company.  All rights reserved.  The methods and techniques described ",
    " * herein are considered trade secrets and/or confidential.  Reproduction",
    " * or distribution, in whole or in part, is forbidden except by express",
    " * written permission of J.D. Edwards World Source Company."]
COPYRIGHT_C = [
    " * Copyright (c) J.D. Edwards World Source Company, 1996", " *",
    " * This unpublished material is proprietary to J.D. Edwards World Source Company.",
    " * All rights reserved.  The methods and techniques described herein are",
    " * considered trade secrets and/or confidential.  Reproduction or",
    " * distribution, in whole or in part, is forbidden except by express",
    " * written permission of J.D. Edwards World Source Company."]

HELP = """Kind "bsfn": a C business function source member (OMW type BSFN) with one or more functions. The result has
the PAR (specs + source) and the .c / .h files; after the restore the developer builds it with BusBuild
(needs_build).

Definition:
  "name"          B + up to 7 characters, e.g. B55DEMO1 (the source member)
  "description"   max 60 characters
  "parent_dll"    the business function DLL the member is linked into (F9860 SIPARDLL), e.g. the site's custom
                  BSFN library; required
  "tables"        table headers to include, e.g. ["F0006", "F55DEMO1"]
  "bsfn_headers"  headers of other business functions to include, e.g. ["B0000130"]
  "functions"     [{"name": "GetDemoStatus", "description": "...", "ds": "D55DEMO1", "body": [C lines]}]
                  name: a C identifier (max 32); ds: its D... data structure (in the system or in
                  new_objects.data_structures; "ds_header": the typedef text when neither has it);
                  body: C code placed in the function after the NULL pointer check - declarations first, then
                  statements; it must return ER_SUCCESS or ER_ERROR. Use lpBhvrCom, lpVoid and lpDS.
""" + common.COMMON_KEYS + """
Example:
  {"name": "B55DEMO1", "description": "Demo Status Functions", "parent_dll": "CDEMO", "tables": ["F55DEMO1"],
   "functions": [{"name": "GetDemoStatus", "description": "Get the status text of a business unit",
                  "ds": "D55DEMO1",
                  "body": ["ID idReturn = ER_SUCCESS;", "",
                           "if (IsStringBlank(lpDS->szCostCenter))", "{",
                           "   lpDS->cErrorFlag = _J('1');", "   idReturn = ER_ERROR;", "}",
                           "return idReturn;"]}],
   "new_objects": {"data_structures": [{"name": "D55DEMO1", "type": "BSFN", "description": "Get Demo Status",
                   "items": [{"dd": "MCU", "io": "IN", "required": true}, {"dd": "DL01", "io": "OUT"},
                             {"dd": "EV01", "field": "cErrorFlag", "io": "OUT"}]}]}}
"""


def check_member(defn: dict, kind: str) -> tuple[str, str, str]:
    """(name, description, parent dll) of a BSFN / NER definition; functions checked."""
    name = lookup.check_name(kind, defn.get("name"), "B55DEMO1" if kind == "bsfn" else "N55DEMO1")
    desc = common.text(defn, "description", name, 60)
    dll = str(defn.get("parent_dll") or "").upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", dll):
        raise BuildError(f"{name}: parent_dll is required: the business function DLL the member is linked into")
    fns = defn.get("functions") or []
    if not fns:
        raise BuildError(f"{name}: at least one function is needed")
    names = [str(f.get("name", "")) for f in fns]
    if len({n.upper() for n in names}) != len(names):
        raise BuildError(f"{name}: duplicate function name")
    for f in fns:
        if not re.fullmatch(r"[A-Za-z_]\w{0,31}", str(f.get("name", ""))):
            raise BuildError(f"{name}: function name {f.get('name')!r}: C identifier of max 32 characters")
        common.text(f, "description", f"{name}.{f['name']}", 60)
        f["ds"] = lookup.check_name("ds", f.get("ds"), "D55DEMO1")
    for t in defn.get("tables", []):
        lookup.check_name("table", t, "F55DEMO1")
    return name, desc, dll


def ds_typedef(name: str, f: dict, specs, when) -> str:
    if f.get("ds_header"):
        return str(f["ds_header"]).replace("\r\n", "\n").replace("\n", "\r\n")
    if isinstance(specs, lookup.Overlay) and name in specs.defs["ds"]:
        return dstr.typedef_of(dstr.resolve(specs.defs["ds"][name], specs.base, "BSFN"), when)
    lay = lookup.ds_layout(specs, name)
    if not lay.members:
        raise BuildError(f"{name}: data structure without members")
    try:
        desc = str(specs.ds(name).get("description") or name)
    except Exception:  # noqa: BLE001  (description is cosmetic)
        desc = name
    return dstr.typedef(name, desc, [(m["item_id"], m["name"], m["type"], m["length"]) for m in lay.members], when)


def section(title: str) -> list[str]:
    return ["/" + "*" * 77, f" * {title}", " " + "*" * 76 + "/"]


def history(user: str, when) -> list[str]:
    return [" *        History:", " *          Date        Programmer  SAR# - Description",
            " *          ----------  ----------  -------------------------------------------",
            f" *   Author {when:%m/%d/%Y}  {user[:10]:<10}  {'':<8} - Created"]


def header(defn: dict, specs, user: str, when) -> str:
    b, desc = defn["name"].upper(), defn["description"]
    L = ["", "/" + STAR, f" *    Header File:  {b}.h", " *", f" *    Description:  {desc} Header File", " *"]
    L += history(user, when) + [" *", " *"] + COPYRIGHT_H + [" " + "*" * 76 + "/", ""]
    L += [f"#ifndef __{b}_H", f"#define __{b}_H", ""]
    L += section("Table Header Inclusions") + [f"#include <{t.lower()}.h>" for t in defn.get("tables", [])] + [""]
    L += section("External Business Function Header Inclusions") + [
        f"#include <{h.lower()}.h>" for h in defn.get("bsfn_headers", [])] + [""]
    L += section("Global Definitions") + [""]
    L += section("Structure Definitions") + [""]
    L += section("DS Template Type Definitions")
    seen = []
    for f in defn["functions"]:
        if f["ds"] not in seen:
            seen.append(f["ds"])
            L += [ds_typedef(f["ds"], f, specs, when).rstrip("\r\n"), ""]
    L += section("Source Preprocessor Definitions") + [
        "#if defined (JDEBFRTN)", "        #undef JDEBFRTN", "#endif", "", "#if defined (WIN32)",
        "        #if defined (WIN32)", "                #define JDEBFRTN(r) __declspec(dllexport) r",
        "        #else", "                #define JDEBFRTN(r) __declspec(dllimport) r", "        #endif", "#else",
        "        #define JDEBFRTN(r) r", "#endif", ""]
    L += section("Business Function Prototypes")
    L += [f"JDEBFRTN (ID) JDEBFWINAPI {f['name']} (LPBHVRCOM lpBhvrCom, LPVOID lpVoid, LPDS{f['ds']} lpDS);"
          for f in defn["functions"]] + ["", ""]
    L += section("Internal Function Prototypes") + ["", f"#endif    /* __{b}_H */", ""]
    return "\r\n".join(L)


def source(defn: dict, user: str, when) -> str:
    b, desc = defn["name"].upper(), defn["description"]
    L = ["#include <jde.h>", "", f"#define {b.lower()}_c", "", "/" + STAR, f" *    Source File:  {b.lower()}",
         " *", f" *    Description:  {desc} Source File", " *"]
    L += history(user, when) + [" *"] + COPYRIGHT_C + [" " + "*" * 76 + "/"]
    L += ["/" + "*" * 74, " * Notes:", " *", " " + "*" * 73 + "/", "", f"#include <{b.lower()}.h>", ""]
    for f in defn["functions"]:
        body = "\n".join(common.lines(f.get("body"), f"{b}.{f['name']} body")).rstrip("\n")
        if not re.search(r"\breturn\b", body):
            raise BuildError(f"{b}.{f['name']}: the body must return ER_SUCCESS or ER_ERROR")
        L += ["", "/" + "*" * 74, f" *  Business Function:  {f['name']}", " *",
              f" *        Description:  {f['description']}", " *", " *         Parameters:",
              " *           LPBHVRCOM           lpBhvrCom    Business Function Communications",
              " *           LPVOID              lpVoid       Void Parameter - DO NOT USE!",
              f" *           LPDS{f['ds']:<16} lpDS         Parameter Data Structure Pointer", " *",
              " " + "*" * 73 + "/", "",
              f"JDEBFRTN (ID) JDEBFWINAPI {f['name']} (LPBHVRCOM lpBhvrCom, LPVOID lpVoid, LPDS{f['ds']} lpDS)",
              "{",
              "   /************************************************************************",
              "    * Check for NULL pointers",
              "    ************************************************************************/",
              "   if ((lpBhvrCom == (LPBHVRCOM) NULL) ||",
              "       (lpVoid    == (LPVOID)    NULL) ||",
              f"       (lpDS      == (LPDS{f['ds']}) NULL))",
              "   {",
              "     jdeErrorSet (lpBhvrCom, lpVoid, (ID) 0, _J(\"4363\"), (LPVOID) NULL);",
              "     return ER_ERROR;",
              "   }",
              "",
              "   {"]
        L += ["   " + ln if ln.strip() else "" for ln in body.split("\n")]
        L += ["   }", "}"]
    L += [""]
    return "\r\n".join(L)


def busfunc(defn: dict, f: dict, dll: str, client_only: bool = False) -> str:
    """BUSFUNC spec: szSourceFileName = the DLL, szAuthor = the source member."""
    a = attrs([("szFcnName", f["name"]), ("szSourceFileName", dll), ("cSibflocn", "1" if client_only else None),
               ("szAuthor", defn["name"].upper()), ("szFcnBriefDesc", f["description"]),
               ("SystemCode", common.system_code(defn)), ("CatObject", "   "), ("CatEvent", "   "),
               ("szDsTmplName", f["ds"]), ("wOrdinal", 0)])
    return f"{XML_DECL}<BSFN {a} {NS_ATTRS}/>"


def f9862(name: str, fns: list, st, keys: dict | None = None) -> str:
    rows = "".join(F9862_ROW.format(
        obnm=escape(name.ljust(10)), fctnm=escape(f["name"].ljust(32)), md=escape(f["description"].ljust(60)),
        user=st.user.ljust(10), jobn=st.workstation.ljust(10), upmj=st.jd, upmt=st.tm, dstnm=f["ds"].ljust(10),
        evsk=(keys or {}).get(f["name"], " " * 36)) for f in fns)
    return f"{ROW_DECL}<table name=\"F9862\">{rows}</table>"


F9863_EMPTY = f"{ROW_DECL}<table name=\"F9863\"></table>"


@api.register("bsfn", "C business function: name B55..., description, parent_dll, tables, functions [{name, "
                      "description, ds, body}]", HELP)
def build(defn: dict, specs) -> api.BuildResult:
    specs = lookup.with_new_objects(specs, defn)
    defn = dict(defn, functions=[dict(f) for f in defn.get("functions") or []])
    b, desc, dll = check_member(defn, "bsfn")
    defn["name"] = b
    sy = common.system_code(defn)
    st = stamp_from(defn)
    h, c = header(defn, specs, st.user, st.now), source(defn, st.user, st.now)
    inner = zip_bytes([Entry(f"BUSFUNC/{f['name']}.xml", busfunc(defn, f, dll).encode("utf-8"), st.zip_time)
                       for f in defn["functions"]])
    f9860 = f9860_row("BSFN", b, desc, sy, st, (("SIPARDLL", dll),))
    srcs = [(f"include\\{b}.h", h), (f"source\\{b}.c", c), (f"include64\\{b}.h", h), (f"source64\\{b}.c", c)]
    manifest = manifest_xml("BSFN", b, desc, [n for n, _ in srcs] + ["specs.zip", "F9860.xml", "F9861.xml",
                                                                     "F9862.xml", "F9863.xml"], name=f"BSFN_{b}")
    members = [(n.replace("\\", "/"), t.encode("utf-8")) for n, t in srcs] + [
        ("specs.zip", inner), ("F9860.xml", f9860.encode("utf-8")), ("F9861.xml", f9861_row(b, st).encode("utf-8")),
        ("F9862.xml", f9862(b, defn["functions"], st).encode("utf-8")), ("F9863.xml", F9863_EMPTY.encode("utf-8")),
        ("manifest.xml", manifest)]
    par = zip_bytes([Entry(n, data, st.zip_time) for n, data in members])
    return api.BuildResult("bsfn", b, "BSFN", par, files={f"{b}.c": c.encode("utf-8"), f"{b}.h": h.encode("utf-8")},
                           needs_build=True, summary=[
                               f"{b}: {len(defn['functions'])} function(s) in {dll}: "
                               + ", ".join(f"{f['name']}({f['ds']})" for f in defn["functions"]),
                               "after the restore: build the member with BusBuild"])
