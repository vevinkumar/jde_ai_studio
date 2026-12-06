"""Data dictionary items and user defined codes: rows written like the data dictionary and UDC applications do,
then the item (OMW type DD, id = alias) or the UDC type (OMW type UDC, id = SY|RT) is added to the project.

DD items and UDCs have no specs: their rows are the object. An existing item or UDC type is replaced only with
"replace": true and only when it is already an object of the project; the old rows are backed up first.
Only the base language is written (no language rows, no glossary text).
"""
from __future__ import annotations

import json
import re

from .. import guard
from ..context import OpError
from ..kernel.omw import omw_session
from ..kernel.omw_par import default_system_code
from . import ToolSpec
from .omw import audit_values, backup, in_project, require_placement, require_udc, settings, with_session
from .schemas import obj

# Data item types: F9210 DTAT, OWTP (EVDT), CLAS, visual assist (SFID, SFMN).
DD_TYPES = {"String": ("A", 2, "", 0, ""), "Char": ("A", 1, "", 0, ""), "Numeric": ("S", 9, "", 0, ""),
            "Date": ("S", 11, "DATEW", 2, "CALENDAR")}
UDC_SEARCH = (25238, "W0005SB")      # visual assist of UDC-edited items
DD_TABLES = ("F9200", "F9202", "F9203", "F9210")


def _definition(args: dict) -> dict:
    d = args.get("definition")
    if not isinstance(d, dict) or not d:
        raise OpError("definition is required (an object)")
    return d


def compressed(text: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", text.upper())


def edit_rule(d: dict, typ: str, size: int) -> dict:
    """F9210 edit rule columns. "udc": "SY|RT" gives the UDC rule and the UDC search form; "edit_rule":
    {"rule": "VALUE", "values": "YN" | "Y N" | ["Y", "N"]} gives OWER VALUE with OER1 = the values separated by
    blanks. A values string without blanks is one value per character for a Char item."""
    er = d.get("edit_rule")
    if d.get("udc") and er:
        raise OpError("give either udc or edit_rule, not both")
    if d.get("udc"):
        m = re.fullmatch(r"([0-9A-Z]{2,4})\|([0-9A-Z]{2})", str(d["udc"]).strip().upper())
        if not m:
            raise OpError("udc: SY|RT, e.g. 55|DM or H00|YN")
        usy, urt = m.groups()
        return {"erul": "UDC", "ero1": usy, "ero2": urt, "ower": "UDC", "oer1": usy, "oer2": urt, "hlp1": "*UDC",
                "cntt": "1"}
    if not er:
        return {}
    if not isinstance(er, dict) or str(er.get("rule", "")).upper() != "VALUE":
        raise OpError("edit_rule: only {\"rule\": \"VALUE\", \"values\": ...} is supported "
                      "(for a UDC rule use \"udc\": \"SY|RT\")")
    v = er.get("values")
    if isinstance(v, list):
        vals = [str(x) for x in v]
    elif isinstance(v, str):
        vals = list(v.strip()) if typ == "Char" and " " not in v.strip() else v.split()
    else:
        vals = []
    if not vals or any(not x.strip() or len(x) > size or " " in x for x in vals) or len(set(vals)) != len(vals):
        raise OpError(f"edit_rule VALUE: give unique values of 1-{size} characters without blanks, got {v!r}")
    if typ == "Date":
        raise OpError("edit_rule VALUE is not supported for Date items")
    if typ == "Numeric" and any(not re.fullmatch(r"-?\d+(\.\d+)?", x) for x in vals):
        raise OpError(f"edit_rule VALUE: a numeric item needs numeric values, got {vals}")
    if d.get("upper") and any(x != x.upper() for x in vals):
        raise OpError(f"edit_rule VALUE: the item is upper case, the values {vals} are not")
    if len(" ".join(vals)) > 40:
        raise OpError("edit_rule VALUE: the values take more than 40 characters")
    return {"ower": "VALUE", "oer1": " ".join(vals)}


def check_dd(d: dict, custom_codes) -> dict:
    """Checked DD definition: alias, type, size, member, texts, system code."""
    a = str(d.get("alias", "")).strip().upper()
    if not re.fullmatch(r"[0-9A-Z#$@]{1,8}", a):
        raise OpError(f"alias {a!r}: 1-8 characters A-Z 0-9 # $ @")
    typ = d.get("type")
    if typ not in DD_TYPES:
        raise OpError(f"type must be one of {', '.join(DD_TYPES)}")
    member = str(d.get("member", ""))
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,39}", member):
        raise OpError("member: letters and digits, at most 40, starting with a letter")
    if typ == "Char":
        size = 1
    elif typ == "Date":
        size = 6
    else:
        try:
            size = int(d.get("size"))
        except (TypeError, ValueError):
            raise OpError("size is required for String and Numeric items") from None
        if not 1 <= size <= (32 if typ == "Numeric" else 999):
            raise OpError(f"size {size} is out of range for a {typ} item")
    decimals = int(d.get("decimals", 0) or 0)
    if decimals and typ != "Numeric" or not 0 <= decimals <= size:
        raise OpError("decimals: only for Numeric items, at most the size")
    alpha = str(d.get("alpha", "")).strip()
    if not alpha or len(alpha) > 40:
        raise OpError("alpha (the alpha description): 1-40 characters")
    row = str(d.get("row", alpha)).strip()
    if len(row) > 60:
        raise OpError("row (the row description): at most 60 characters")
    col = [str(c) for c in (d.get("column") or [])]
    if len(col) > 3 or any(len(c) > 20 for c in col):
        raise OpError("column: at most 3 heading lines of at most 20 characters")
    sy = str(d.get("system_code") or default_system_code(a))
    if sy not in custom_codes:
        raise OpError(f"system_code {sy} is not a custom system code ({', '.join(custom_codes)})")
    return {"alias": a, "type": typ, "size": size, "member": member, "decimals": decimals, "alpha": alpha,
            "row": row, "column": (col + ["", "", ""])[:3], "system_code": sy}


@with_session
def dd_create(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    d = _definition(args)
    c = check_dd(d, ctx.policy.custom_system_codes)
    a = guard.require_name(ctx, c["alias"])
    require_placement(project, "DD")
    rule = edit_rule(d, c["type"], c["size"])
    cfg = settings(ctx)
    s = omw_session(ctx)
    t = s.tables
    old = {tb: t.select(tb, [a]) for tb in DD_TABLES}
    exists = any(old.values())
    _replace_check(ctx, project, a, "DD", exists, bool(d.get("replace")))
    other = sorted({r["dtai"].strip() for r in t.select("F9210", [c["member"]], 2)} - {a})
    if other:
        raise OpError(f"member {c['member']} is already used by {', '.join(other)}")
    dtat, owtp, clas, sfid, sfmn = DD_TYPES[c["type"]]
    if d.get("udc"):
        sfid, sfmn = UDC_SEARCH
    result = {"project": project, "alias": a, "type": c["type"], "size": c["size"], "member": c["member"]}
    if exists:
        result["backup"] = backup(ctx, f"DD_{a}", "before_replace",
                                  json.dumps(old, indent=1, default=str).encode("utf-8"), "json")
        for tb in DD_TABLES:
            if old[tb]:
                t.delete(tb, 1, [a])
        result["replaced"] = {tb: len(rows) for tb, rows in old.items()}
        result["cache"] = s.purge_dd_cache(a)
    st = audit_values(s, "P92001")
    sy = c["system_code"]
    t.insert("F9200", dict(dtai=a, sy=sy, syr=sy, gg=str(d.get("glossary_group", "D"))[:1], **st), strict=False)
    col = c["column"]
    t.insert("F9202", dict(dtai=a, lngp="", syr="", ch1=col[0], ch2=col[1], ch3=col[2], dscr=c["row"]),
             strict=False)
    t.insert("F9203", dict(dtai=a, lngp="", syr="", dsca=c["alpha"], dscc=compressed(c["alpha"])[:40], scrn=""),
             strict=False)
    yn = lambda k: "Y" if d.get(k) else "N"  # noqa: E731
    t.insert("F9210", dict(
        dtai=a, clas=clas, dtat=dtat, dtas=c["size"], dtad=c["decimals"],
        cdec=str(d.get("display_decimals", c["decimals"])), dval=str(d.get("default", "")),
        owdi=c["member"], owtp=str(owtp), cntt=rule.get("cntt", "4"), scfg="N", uper=yn("upper"),
        albk=yn("allow_blank"), sfid=sfid, sfmn=sfmn, plfg="N", ddid=0, auin="N", rls="",
        **{k: v for k, v in rule.items() if k != "cntt"}, **st), strict=False)
    result["written"] = list(DD_TABLES)
    result["added_to_project"] = _add(ctx, s, project, a, "DD", cfg["release"])
    return result


def check_udc(d: dict) -> dict:
    sy, rt = str(d.get("system_code", "")).strip(), str(d.get("type", "")).strip().upper()
    if not re.fullmatch(r"5[5-9]", sy):
        raise OpError("system_code: a custom system code 55-59")
    if not re.fullmatch(r"[0-9A-Z]{2}", rt):
        raise OpError("type: 2 characters A-Z 0-9")
    try:
        cdl = int(d.get("code_length", 2))
    except (TypeError, ValueError):
        raise OpError("code_length: 1-10") from None
    if not 1 <= cdl <= 10:
        raise OpError("code_length: 1-10")
    desc = str(d.get("description", "")).strip()
    if not desc or len(desc) > 30:
        raise OpError("description: 1-30 characters")
    values = d.get("values") or []
    if not isinstance(values, list) or not values or not all(isinstance(v, dict) for v in values):
        raise OpError("values: a list of {code, description, description2?, special?, hard_coded?}")
    codes = [str(v.get("code", "")) for v in values]
    if len(set(codes)) != len(codes) or any(not c.strip() or len(c) > cdl for c in codes):
        raise OpError(f"codes must be unique, not blank and at most code_length ({cdl}) characters")
    if d.get("numeric") and any(not c.strip().isdigit() for c in codes):
        raise OpError("numeric UDC: every code must be digits")
    for v in values:
        if not str(v.get("description", "")).strip() or len(str(v["description"])) > 30 or \
                len(str(v.get("description2", ""))) > 30 or len(str(v.get("special", ""))) > 10:
            raise OpError(f"code {v.get('code')!r}: description 1-30, description2 at most 30, special at most 10 "
                          "characters")
    return {"system_code": sy, "type": rt, "code_length": cdl, "description": desc, "values": values}


@with_session
def udc_create(ctx, args):
    guard.require_write_env(ctx)
    project = guard.require_project(ctx, args.get("project", ""))
    d = _definition(args)
    c = check_udc(d)
    sy, rt = c["system_code"], c["type"]
    name = require_udc(ctx, sy, rt)
    require_placement(project, "UDC")
    cfg = settings(ctx)
    s = omw_session(ctx)
    t = s.tables
    old = {"F0004": t.select("F0004", [sy, rt]), "F0005": t.select("F0005", [sy, rt])}
    exists = any(old.values())
    _replace_check(ctx, project, name, "UDC", exists, bool(d.get("replace")))
    result = {"project": project, "udc": name, "values": len(c["values"])}
    if exists:
        result["backup"] = backup(ctx, f"UDC_{sy}_{rt}", "before_replace",
                                  json.dumps(old, indent=1, default=str).encode("utf-8"), "json")
        if old["F0005"]:
            t.delete("F0005", 1, [sy, rt])
        if old["F0004"]:
            t.delete("F0004", 1, [sy, rt])
        result["replaced"] = {tb: len(rows) for tb, rows in old.items()}
    st = audit_values(s, "EP0004A")
    t.insert("F0004", dict(sy=sy, rt=rt, dl01=c["description"], useq=0, ucd1="", cdl=c["code_length"],
                           ln2="Y" if d.get("two_lines") else "N", cnum="Y" if d.get("numeric") else "N",
                           mrct="", mrty="", **st), strict=False)
    for v in c["values"]:
        t.insert("F0005", dict(sy=sy, rt=rt, ky=str(v["code"]).rjust(10), dl01=str(v["description"]),
                               dl02=str(v.get("description2", "")), sphd=str(v.get("special", "")), udco="",
                               hrdc="Y" if v.get("hard_coded") else "N", **st), strict=False)
    result["added_to_project"] = _add(ctx, s, project, name, "UDC", cfg["release"])
    return result


def _replace_check(ctx, project: str, name: str, otype: str, exists: bool, replace: bool) -> None:
    if not exists:
        return
    if not replace:
        raise OpError(f"{otype} {name} already exists (set \"replace\": true to replace an object of project "
                      f"{project})")
    if not in_project(ctx, project, name, otype):
        raise OpError(f"{otype} {name} exists but is not an object of project {project}: not replaced")


def _add(ctx, s, project: str, name: str, otype: str, release: str) -> bool:
    if in_project(ctx, project, name, otype):
        return False
    rc = s.pti("ptiOMWAddObjectToProject", project, name, otype, release)
    if rc != 0:
        raise OpError(f"{otype} {name} was written, but adding it to project {project} failed (OMW rc {rc})")
    return True


DD_DEF = {"type": "object", "description":
          "{alias, type: String|Char|Numeric|Date, size (String, Numeric), member (C member name base), alpha, "
          "row?, column? [up to 3 heading lines], system_code?, decimals?, display_decimals?, upper?, "
          "allow_blank?, default?, glossary_group?, udc? 'SY|RT', edit_rule? {rule: VALUE, values}, replace?}"}
UDC_DEF = {"type": "object", "description":
           "{system_code 55-59, type (2 characters), description, code_length?, numeric?, two_lines?, "
           "values: [{code, description, description2?, special?, hard_coded?}], replace?}"}
PRJ = {"type": "string", "maxLength": 30, "description": "OMW project (build project for DD items, "
                                                           "<BASE>_<NN>N for UDCs)"}

TOOLS = [
    ToolSpec("jde_dd_create", "Create a data dictionary item (F9200, F9202, F9203, F9210) and add it to the "
                              "build project. replace: true replaces an item of the same project.",
             obj(["project", "definition"], project=PRJ, definition=DD_DEF),
             dd_create, access="write", action="dd_create"),
    ToolSpec("jde_udc_create", "Create a user defined code type with its values (F0004, F0005) and add it to the "
                               "no-build project <BASE>_<NN>N. replace: true replaces a UDC of the same project.",
             obj(["project", "definition"], project=PRJ, definition=UDC_DEF),
             udc_create, access="write", action="udc_create"),
]
