"""Event rule compiler: lines of the ER mini-language -> GBRSPEC statement XML.

Lines (one statement each):
  // comment (max 80 characters)
  If <cond> [And|Or <cond>]...  /  Else  /  End If          While <cond> [And|Or <cond>]...  /  End While
      cond = <operand> <op> <operand>, op one of = != < > <= >=
  <target> = <operand>                                     assignment
  <target> = <expression>                                  Expression Manager: + - * / ^ ( ) functions (ER_FUNCS)
  <System Function>(<arg>, ...)                             any system function of the catalog (data/er_catalog.json)
  Hide RC|RV <DD> / Show RC|RV <DD>                         Suppress Section Write / Stop Section Processing
  Do Custom Section(RS <title>)
  Set User Selection(BC <T>.<DD>, <op>, <operand>, And|Or|None)   Set Selection Append Flag(Yes|No)
  Set User Sequence(BC <T>.<DD>, Ascending|Descending)           Set Sequence Append Flag(Yes|No)
  Clear User Selection / Clear User Sequence
  <TABLE>.FetchSingle(<index>) <opnd> = <KEY>, <opnd> <- <COLUMN>, ...     Table I/O (Select, SelectAll(),
  <TABLE>.FetchNext(<index>) ..., Insert() <opnd> -> <COL>, Update(<index>) keys + ->, Delete(<index>) keys
  <Function>(<DS>) <opnd> -> <member>, <opnd> <- <member>, <opnd> <> <member>          business function call
  Call Report(<R...>, <VERSION>|VA x|PO x[, Async]) <opnd> -> <member>, ...          report interconnect
Operands: VA <variable>, BC <TABLE>.<DD>, RV <DD>, RC <DD>, "literal", SV <system variable>, CO <constant>,
SL <system value>, PO <member>, RI <member>, BF <member> (named event rules), TC <alias> (table event rules),
FC / GC / GB / QC / FI / TV (applications), <Blank>, <Null>, <Null Date>.

The context (dict) says which operands exist: see new_context(). Problems that do not stop the build are added to
ctx["warnings"].
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

from . import datatypes as T
from . import lookup
from .errors import BuildError
from .par import attrs as _attrs
from .par import qa as _qa

ER_OPERAND = (r'VA \w+|BC \w+\.\w+|RV \w+|SV \w+|CO \w+|SL \w+|PO \w+|RI \w+|BF \w+|FC \w+|GC \w+|GB \w+|'
              r'QC \w+|FI \w+|TC \w+|TV \w+|<Blank>|<Null Date>|<Null>|"[^"]*"')
COMMENT_MAX = 80

_CATALOG: dict | None = None


def catalog() -> dict:
    """System functions (name -> variants) and SV / CO / SL names with their XML (data/er_catalog.json)."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = json.loads((Path(__file__).parent / "data" / "er_catalog.json").read_text(encoding="utf-8"))
    return _CATALOG


# Special literals: <Blank> = LiteralString "! !", <Null> = LiteralInt 0, <Null Date> = special value 6
ER_SPECIAL = {
    "<Blank>": '<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>! !</LiteralString></DSOBJLiteralItem>'
               "</DSOBJLiteral>",
    "<Null>": '<DSOBJLiteral><DSOBJLiteralItem idEVDT="Int"><LiteralInt>0</LiteralInt></DSOBJLiteralItem></DSOBJLiteral>',
    "<Null Date>": '<DSOBJSpecialValue nType="6"/>'}
# comparison -> (eCompType, wording); "=" has no eCompType
ER_OPS = {"=": (None, "is equal to"), "!=": ("NOT_EQ", "is not equal to"), ">": ("GR", "is greater than"),
          "<": ("LE", "is less than"), ">=": ("GR_OR_EQ", "is greater than or equal to"),
          "<=": ("LE_OR_EQ", "is less than or equal to")}
ER_COND = re.compile(rf'({ER_OPERAND})\s*(!=|<=|>=|=|<|>)\s*({ER_OPERAND})(?:\s+(And|Or)\s+|\s*$)')


def new_context(specs, **kw) -> dict:
    """Compiler context. Keys:
      specs      SpecProvider (Table I/O, business function and report call layouts, DD texts)
      view       business view of the section (criteria headers, BC operands)
      va         {variable name: (DSOBJVariable xml, type)}
      bc         {(table, dd): type}           BC operands
      rv / rc    {dd: (object id, type)}       report variable / report constant objects of the section
      rs         {conditional section title: section id}
      sid        section id
      po / ri / bf   {"name": template, "items": {member: (item id, type)}}  PO / RI / BF operands
      tc         {"table": name, "cols": {alias: (1-based seq, type)}}         TC operands (table event rules)
      call_targets  {report: [interconnect items]}  Call Report targets defined in the same change
    Application keys (fc, gc, fi, tv, pb, sf, hc, tp, tabs, grid_oid, gview, pc, subform, call_form, form,
    bc_view) are filled by the application generator."""
    ctx = {"specs": specs, "view": None, "va": {}, "bc": {}, "rv": {}, "rc": {}, "rs": {}, "sid": 0, "po": None,
           "ri": None, "warnings": []}
    ctx.update(kw)
    ctx.setdefault("warnings", [])
    return ctx


def warn(ctx: dict, msg: str) -> None:
    ctx.setdefault("warnings", []).append(msg)


def _dbref(table: str | None, dd: str) -> str:
    return f"<et:Dbref {_attrs([('szTable', table), ('szDict', dd)])}/>"


def _members(ctx: dict, key: str, ref: str, label: str, needed: str) -> tuple[int, str]:
    spec = ctx.get(key)
    if not spec:
        raise BuildError(f"ER: {label} {ref} {needed}")
    if ref not in spec["items"]:
        raise BuildError(f"ER: {spec['name']} has no member {ref} (members: {', '.join(spec['items'])})")
    return spec["items"][ref]


def operand(tok: str, ctx: dict) -> tuple[str, str | None]:
    """(DSOBJ xml, data type or None for literals) of one operand."""
    if tok.startswith('"'):
        return ("<DSOBJLiteral><DSOBJLiteralItem idEVDT=\"String\"><LiteralString>"
                f"{escape(tok[1:-1])}</LiteralString></DSOBJLiteralItem></DSOBJLiteral>"), None
    if tok in ER_SPECIAL:
        return ER_SPECIAL[tok], None
    kind, ref = tok.split(" ", 1)
    if kind == "TV":
        tv = ctx.get("tv")
        if tv is None:
            raise BuildError(f"ER: TV {ref} is only valid in an application")
        if ref not in tv:
            raise BuildError(f"ER: no text variable TV {ref} on form {ctx.get('form')} (known: {', '.join(tv) or 'none'})")
        return f'<DSOBJTextVariable idObject="{tv[ref]}"/>', "String"
    if kind in ("FC", "GC", "FI"):
        objs = ctx.get(kind.lower())
        if objs is None:
            raise BuildError(f"ER: {kind} {ref} is only valid in an application")
        if ref not in objs:
            raise BuildError(f"ER: no {kind} {ref} on form {ctx.get('form')} (known: {', '.join(objs) or 'none'})")
        oid, typ = objs[ref]
        if kind == "FC":
            return f'<DSOBJFormControl idObject="{oid}"/>', typ
        if kind == "GC":
            return (f'<DSOBJGridColumn szView="{ctx.get("gview") or ctx["view"]}" idGrid="{ctx.get("grid_oid") or 1}" '
                    f'idObject="{oid}"/>'), typ
        return f'<DSOBJMember szTmplName="{ctx["form"]}" idItem="{oid}"/>', typ
    if kind == "RI":
        iid, typ = _members(ctx, "ri", ref, "RI", 'needs "interconnect" members in the report definition')
        return f'<DSOBJMember szTmplName="{ctx["ri"]["name"]}" idItem="{iid}"/>', typ
    if kind == "PO":
        iid, typ = _members(ctx, "po", ref, "PO", 'needs a "po_template"')
        return f'<DSOBJMember szTmplName="{ctx["po"]["name"]}" idItem="{iid}"/>', typ
    if kind == "BF":
        iid, typ = _members(ctx, "bf", ref, "BF", "is only valid in a named event rule")
        return f'<DSOBJMember szTmplName="{ctx["bf"]["name"]}" idItem="{iid}"/>', typ
    if kind == "TC":
        tc = ctx.get("tc")
        if not tc:
            raise BuildError(f"ER: TC {ref} is only valid in table event rules")
        if ref not in tc["cols"]:
            raise BuildError(f"ER: {tc['table']} has no column {ref} (columns: {', '.join(tc['cols'])})")
        seq, typ = tc["cols"][ref]
        return f'<DSOBJTableColumn iSeq="{seq}">{_dbref(tc["table"], ref)}</DSOBJTableColumn>', typ
    if kind in ("SV", "CO", "SL"):
        known = catalog()[kind.lower()]
        if ref not in known:
            what = {"SV": "system variable", "CO": "constant", "SL": "system value"}[kind]
            near = difflib.get_close_matches(ref, list(known), 5, 0.5)
            raise BuildError(f"ER: unknown {what} {kind} {ref} (close names: {', '.join(near) or 'none'}; "
                             f"all: {', '.join(known)})")
        x = known[ref]["xml"]
        return x, re.search(r'idEVDT="([^"]*)"', x).group(1)
    if kind in ("GB", "QC"):
        if "gc" not in ctx:
            raise BuildError(f"ER: {kind} {ref} is only valid in an application")
        if ref not in ctx["gc"]:
            raise BuildError(f"ER: no grid column {ref} on form {ctx.get('form')} "
                             f"(known: {', '.join(ctx['gc']) or 'none'})")
        oid, typ = ctx["gc"][ref]
        grid = ctx.get("grid_oid") or 1
        if kind == "GB":
            return f'<DSOBJGridBuffColumn idGrid="{grid}" idObject="{oid}"/>', typ
        return f'<DSOBJQBEGridColumn szView="{ctx.get("gview") or ctx["view"]}" idGrid="{grid}" idObject="{oid}"/>', typ
    if kind == "VA":
        if ref not in ctx["va"]:
            raise BuildError(f"ER: unknown variable VA {ref} (declared: {', '.join(ctx['va']) or 'none'})")
        return ctx["va"][ref]
    if kind == "BC":
        table, dd = ref.split(".")
        if (table, dd) not in ctx["bc"]:
            raise BuildError(f"ER: BC {ref} is not a column of the section's business view "
                             f"{ctx.get('view') or '(none)'} - add it as a column or to bc_types")
        view = ctx.get("bc_view", {}).get((table, dd)) or ctx["view"]
        return (f'<DSOBJBSTableColumn szView="{view}">{_dbref(table, dd)}</DSOBJBSTableColumn>',
                ctx["bc"][(table, dd)])
    if kind == "RC":
        if ref not in ctx["rc"]:
            raise BuildError(f"ER: no column RC {ref} in section {ctx['sid']} (columns: {', '.join(ctx['rc']) or 'none'})")
        oid, dtype = ctx["rc"][ref]
        return f'<DSOBJReportConstant idSection="{ctx["sid"]}" idConstant="{oid}"/>', dtype
    if ref not in ctx["rv"]:
        if ref in ctx["rc"]:
            raise BuildError(f"ER: column {ref} comes from a table - there is no RV for it, use RC {ref}")
        raise BuildError(f"ER: no report variable object RV {ref} in section {ctx['sid']} "
                         f"(known: {', '.join(ctx['rv']) or 'none'})")
    oid, dtype = ctx["rv"][ref]
    return f'<DSOBJReportVariable idSection="{ctx["sid"]}" idVariable="{oid}"/>', dtype


# --- Expression Manager ---------------------------------------------------------------------------------------------
# function -> (argument counts, return type); arguments are stored in reverse order
ER_FUNCS = {
    "concat": ((2,), "String"), "substr": ((3,), "String"), "rtrim": ((1, 2), "String"),
    "ltrim": ((1, 2), "String"), "lpad": ((3,), "String"), "rpad": ((3,), "String"), "upper": ((1,), "String"),
    "lower": ((1,), "String"), "indent": ((3,), "String"), "length": ((1,), "Int"),
    "round": ((2,), "MathNumeric"), "abs": ((1,), "MathNumeric"), "floor": ((1,), "MathNumeric"),
    "ceil": ((1,), "MathNumeric"), "sign": ((1,), "MathNumeric"), "sqrt": ((1,), "MathNumeric"),
    "pow10": ((1,), "MathNumeric"), "mod": ((2,), "MathNumeric"), "pow": ((2,), "MathNumeric"),
    "date_today": ((0,), "JDEDate"), "date_year": ((1,), "MathNumeric"), "date_month": ((1,), "MathNumeric"),
    "date_day": ((1,), "MathNumeric"), "add_days": ((2,), "JDEDate"), "add_months": ((2,), "JDEDate"),
    "last_day": ((1,), "JDEDate"), "next_day": ((2,), "JDEDate"), "days_between": ((2,), "MathNumeric"),
    "months_between": ((2,), "MathNumeric"), "get_users_tz": ((0,), "String"),
    "utc_get_cur_time": ((0,), "JDE UTime"), "utc_add_days": ((2,), "JDE UTime"),
    "utc_add_hours": ((2,), "JDE UTime"), "utc_add_minutes": ((2,), "JDE UTime"),
    "utc_add_seconds": ((2,), "JDE UTime"), "utc_days_between": ((2,), "Int"),
    "utc_get_year": ((2,), "Int"), "utc_get_month": ((2,), "Int"), "utc_get_day": ((2,), "Int"),
    "utc_get_hour": ((2,), "Int"), "utc_get_minute": ((2,), "Int"), "utc_get_second": ((2,), "Int"),
    "sin": ((1,), "MathNumeric"), "cos": ((1,), "MathNumeric"), "atan2": ((2,), "MathNumeric"),
    "utc_add_months": ((2,), "JDE UTime")}
ARITH = {"+", "-", "*", "/", "^"}     # ^ = power, binds tighter than * and /
_EXPR_TOK = re.compile(rf"\s*(?:({ER_OPERAND})|'([^']*)'|(\d+(?:\.\d+)?)|([a-z_][a-z0-9_]*)\s*(?=\()|([-+*/^(),]))")


def expr_literal(v: str) -> str:
    """String literal of an expression or function argument; a value with a leading or trailing blank is
    stored between '!'."""
    if v[:1] == " " or v[-1:] == " ":
        v = f"!{v}!"
    return (f'<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>{escape(v)}</LiteralString>'
            "</DSOBJLiteralItem></DSOBJLiteral>")


def expression(text: str, ctx: dict, line: str) -> tuple[str, str, str | None]:
    """Parse an Expression Manager expression. Returns (DSOBJOperationHeader xml, display text, return type or
    None for a bare literal)."""
    toks, pos = [], 0
    while pos < len(text):
        m = _EXPR_TOK.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise BuildError(f"ER: cannot parse expression at '{text[pos:]}': {line}")
        pos = m.end()
        if m.group(1):
            t = m.group(1)
            if t in ("<Null>", "<Null Date>"):
                raise BuildError(f"ER: {t} is not supported in expressions (use <Blank>, a number or a variable): {line}")
            toks.append(("lit", " ") if t == "<Blank>" else ("lit", t[1:-1]) if t.startswith('"') else ("opnd", t))
        elif m.group(2) is not None:
            toks.append(("lit", m.group(2)))
        elif m.group(3):
            toks.append(("num", m.group(3)))
        elif m.group(4):
            toks.append(("func", m.group(4)))
        else:
            toks.append(("p", m.group(5)))
    i = 0

    def peek(*vals):
        return i < len(toks) and toks[i][0] == "p" and toks[i][1] in vals

    def advance():
        nonlocal i
        i += 1

    def take(val):
        if not peek(val):
            got = toks[i][1] if i < len(toks) else "end of line"
            raise BuildError(f"ER: expected '{val}' in expression, got '{got}': {line}")
        advance()

    def binary(sub, ops):
        node = sub()
        while peek(*ops):
            op = toks[i][1]
            advance()
            node = ("op", op, [node, sub()])
        return node

    def expr():
        return binary(term, "+-")

    def term():
        return binary(power, "*/")

    def power():
        return binary(factor, "^")

    def factor():
        if i >= len(toks):
            raise BuildError(f"ER: expression ends early: {line}")
        kind, val = toks[i]
        if kind == "p" and val == "(":
            advance()
            node = expr()
            take(")")
            return ("paren", node)
        if kind == "p" and val == "-" and i + 1 < len(toks) and toks[i + 1][0] == "num":
            advance()
            advance()
            return ("num", "-" + toks[i - 1][1])
        if kind == "func":
            if val not in ER_FUNCS:
                raise BuildError(f"ER: unknown expression function {val} (known: {', '.join(sorted(ER_FUNCS))})")
            advance()
            take("(")
            args = []
            if not peek(")"):
                args.append(expr())
                while peek(","):
                    advance()
                    args.append(expr())
            take(")")
            counts = ER_FUNCS[val][0]
            if len(args) not in counts:
                raise BuildError(f"ER: {val} takes {' or '.join(map(str, counts))} argument(s), got {len(args)}: {line}")
            if val in ("ltrim", "rtrim") and len(args) == 1:
                args.append(("lit", " "))
            return ("op", val, args)
        if kind in ("opnd", "lit", "num"):
            advance()
            return (kind, val)
        raise BuildError(f"ER: unexpected '{val}' in expression: {line}")

    root = expr()
    if i != len(toks):
        raise BuildError(f"ER: unexpected '{toks[i][1]}' in expression: {line}")

    def show(n):
        if n[0] == "paren":
            return f"({show(n[1])})"
        if n[0] == "opnd":
            return f"[{n[1]}]"
        if n[0] == "lit":
            return "'" + n[1] + "'"
        if n[0] == "num":
            return n[1]
        if n[1] in ARITH:
            return f"{show(n[2][0])}{n[1]}{show(n[2][1])}"
        return f"{n[1]}({','.join(show(a) for a in n[2])})"

    def build(n) -> tuple[str, str | None]:
        if n[0] == "paren":
            return build(n[1])
        if n[0] in ("lit", "num"):
            return expr_literal(n[1]), None
        if n[0] == "opnd":
            return operand(n[1], ctx)
        name, args = n[1], n[2]
        rtype = "MathNumeric" if name in ARITH else ER_FUNCS[name][1]
        parts = []
        for a in reversed(args):
            x, t = build(a)
            attr = f" idEVDT={_qa(t)}" if t and t != "String" else ""
            parts.append(f"<DSOBJCalcArgument{attr}>{x}</DSOBJCalcArgument>")
        coll = f"<ArgumentCollection>{''.join(parts)}</ArgumentCollection>" if parts else "<ArgumentCollection/>"
        return (f"<DSOBJOperationHeader szOperationType={_qa(name)} idReturnDataType={_qa(rtype)}>{coll}"
                "</DSOBJOperationHeader>"), rtype

    inner = root[1] if root[0] == "paren" else root
    x, rtype = build(inner)
    if inner[0] != "op":   # a single value: "=" operation with one argument
        attr = f" idEVDT={_qa(rtype)}" if rtype and rtype != "String" else ""
        x = (f'<DSOBJOperationHeader szOperationType="=" idReturnDataType={_qa(rtype or "String")}>'
             f"<ArgumentCollection><DSOBJCalcArgument{attr}>{x}</DSOBJCalcArgument></ArgumentCollection>"
             "</DSOBJOperationHeader>")
    return x, show(root), rtype


def _maps(text: str, ops: str, line: str) -> list[tuple[str, str, str]]:
    """'<operand> <op> <NAME>, ...' -> [(operand, op, name)]."""
    maps, pos = [], 0
    pat = re.compile(rf"\s*({ER_OPERAND})\s*({ops})\s*(\w+)\s*(?:,|$)")
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = pat.match(text, pos)
        if not m:
            raise BuildError(f"ER: cannot parse mapping '{text[pos:].strip()}' in: {line}")
        maps.append(m.groups())
        pos = m.end()
    return maps


# --- Table I/O ------------------------------------------------------------------------------------------------------
FILE_IO_OPS = {"FetchSingle": ("FETCH_SINGLE", {"=", "<-"}), "Select": ("SELECT", {"="}),
               "FetchNext": ("FETCH_NEXT", {"<-"}), "Insert": ("INSERT", {"->"}), "Update": ("UPDATE", {"=", "->"}),
               "Delete": ("DELETE", {"="})}
COPY_WORDS = {"=": "EQUAL", "<-": "OUT", "->": "IN"}
_READ_ONLY = ('"', "SV ", "CO ", "SL ", "<")


def table_io(name: str, table: str, index: int, maps: list, ctx: dict, line: str) -> str:
    """GBRFileIOOp: params ordered by column sequence; page = key count of the index; displaySeq = key position
    (left out for the first key, -1 for a non-key column)."""
    op, allowed = FILE_IO_OPS[name]
    lay = lookup.table_layout(ctx["specs"], table)
    if index not in lay.indexes:
        raise BuildError(f"ER: {table} has no index {index} (indexes: {sorted(lay.indexes)}): {line}")
    keys, params = lay.indexes[index], []
    for opnd, mop, alias in maps:
        if mop not in allowed:
            raise BuildError(f"ER: {name} allows {', '.join(sorted(allowed))}, not {mop}: {line}")
        if alias not in lay.cols:
            raise BuildError(f"ER: {table} has no column {alias}: {line}")
        iseq, ctype = lay.cols[alias][0], lay.cols[alias][1]
        if mop == "=" and alias not in keys:
            raise BuildError(f"ER: {alias} is not a key of {table} index {index} ({', '.join(keys)}): {line}")
        if mop == "<-" and opnd.startswith(_READ_ONLY):
            raise BuildError(f"ER: cannot fetch into {opnd}: {line}")
        x, otyp = operand(opnd, ctx)
        if otyp and otyp != ctype:
            warn(ctx, f"ER maps {otyp} {opnd} to {ctype} {table}.{alias}: {line}")
        pos = keys.index(alias) if alias in keys else -1
        d = re.search(r'szDict="([^"]+)"', x)
        item = _attrs([("itemId", 0), ("page", len(keys)), ("displaySeq", pos or None),
                       ("copyWord", COPY_WORDS[mop]), ("dictionaryId", d and d.group(1)),
                       ("dataItem", opnd[:30])])
        params.append((iseq, f"<GBRParam idEVDT={_qa(ctype)}><DSItem {item}><DsObjFrom>{x}</DsObjFrom><DsObjTo>"
                             f'<DSOBJTableColumn iSeq="{iseq}">{_dbref(table, alias)}</DSOBJTableColumn>'
                             "</DsObjTo></DSItem></GBRParam>"))
    eq = {a for _, mop, a in maps if mop == "="}
    if op in ("FETCH_SINGLE", "UPDATE", "DELETE") and not eq:
        raise BuildError(f"ER: {name} without key mapping would affect every row: {line}")
    if op in ("FETCH_SINGLE", "UPDATE") and (missing := [k for k in keys if k not in eq]):
        warn(ctx, f"{table} {name} on index {index} without key(s) {', '.join(missing)}: {line}")
    if op == "INSERT" and (missing := [k for k in keys if k not in {a for _, _, a in maps}]):
        warn(ctx, f"{table} insert without key column(s) {', '.join(missing)}: {line}")
    return (f'<GBRFileIOOp operation="{op}" indexId="{index}"><DSOBJFileIO nType="Table" Name="{table}"/>'
            + "".join(p for _, p in sorted(params, key=lambda t: t[0])) + "</GBRFileIOOp>")


def select_all(table: str, ctx: dict) -> str:
    """GBRFileIOOp SELECT_ALL: no indexId, one EMPTY parameter."""
    lookup.table_layout(ctx["specs"], table, need_types=False)
    return (f'<GBRFileIOOp operation="SELECT_ALL"><DSOBJFileIO nType="Table" Name="{table}"/>'
            '<GBRParam idEVDT="NoType"><DSItem itemId="0" copyWord="EMPTY"><DsObjFrom><DSOBJUndefined/></DsObjFrom>'
            "<DsObjTo><DSOBJUndefined/></DsObjTo></DSItem></GBRParam></GBRFileIOOp>")


# --- business function and report calls -----------------------------------------------------------------------------
_CALL_WORDS = {"->": "IN", "<-": "OUT", "<>": "INANDOUT"}


def _param(item: int, mtype: str, opnd: str, op: str, ctx: dict, where: str, line: str) -> str:
    if op != "->" and opnd.startswith(_READ_ONLY):
        raise BuildError(f"ER: {opnd} can only be passed in (->): {line}")
    x, otyp = operand(opnd, ctx)
    if otyp and otyp != mtype:
        warn(ctx, f"ER maps {otyp} {opnd} to {mtype} {where}: {line}")
    return f'<ERPARAM idItem="{item}" idType={_qa(mtype)} wCopyWord="{_CALL_WORDS[op]}">{x}</ERPARAM>'


def bsfn_call(func: str, tmpl: str, maps: list, ctx: dict, line: str) -> str:
    """GBRBF: parameters by data structure item id (members named by member name or DD alias)."""
    ds = lookup.ds_layout(ctx["specs"], tmpl)
    params = []
    for opnd, op, ref in maps:
        try:
            m = ds.resolve(ref)
        except KeyError as e:
            raise BuildError(f"ER: {e.args[0]}: {line}") from None
        params.append((m["item_id"], _param(m["item_id"], m["type"], opnd, op, ctx, f"{tmpl}.{ref}", line)))
    missing = [m["name"] for m in ds.members if m["required"] and m["item_id"] not in {p[0] for p in params}]
    if missing:
        warn(ctx, f"{func}: required member(s) {', '.join(missing)} of {tmpl} not passed: {line}")
    return (f"<GBRBF szFuncName={_qa(func)} szTmplName={_qa(tmpl)}>" + "".join(p for _, p in sorted(params))
            + "</GBRBF>")


def interconnect_items(items: list[dict], where: str) -> dict[str, tuple[int, str, dict]]:
    """Report interconnect members [{"field": "szCompany_CO", "dd": "CO", "size": 5}, ...] ->
    {field: (item id = position, type from the field prefix, item)}."""
    out = {}
    for n, it in enumerate(items, start=1):
        f = str(it.get("field") or "")
        typ = T.type_from_field(f)
        if typ not in (T.STRING, T.CHAR, T.MATH, T.DATE):
            raise BuildError(f"{where}: interconnect member {f!r} must start with sz, c, mn or jd")
        if typ == T.STRING and not isinstance(it.get("size"), int):
            raise BuildError(f"{where}: String interconnect member {f} needs size (DD length)")
        if f in out:
            raise BuildError(f"{where}: duplicate interconnect member {f}")
        if not it.get("dd"):
            raise BuildError(f"{where}: interconnect member {f} needs dd (data dictionary alias)")
        out[f] = (n, typ, it)
    return out


def _report_target(name: str, ctx: dict) -> tuple[str, dict[str, tuple[int, str]]]:
    """(template name, {member: (item, type)}) of a called report: from call_targets of the definition, or the
    report's interconnect data structure (a DS layout named like the report); "No DS Name" without members."""
    targets = ctx.get("call_targets") or {}
    if name in targets:
        items = interconnect_items(targets[name], f"call target {name}")
        return (name if items else "No DS Name"), {f: (i, t) for f, (i, t, _) in items.items()}
    try:
        ds = lookup.ds_layout(ctx["specs"], name)
    except BuildError:
        raise BuildError(f"Call Report {name}: no interconnect layout - add \"call_targets\": {{\"{name}\": "
                         "[members]}} (empty list = no interconnect) or export the report's specs") from None
    return (name if ds.members else "No DS Name"), {m["name"]: (m["item_id"], m["type"]) for m in ds.members}


def report_call(target: str, version: str, is_async: bool, maps: list, ctx: dict, line: str) -> str:
    """GBRRI: version as literal, VA or PO operand; flags 1 = asynchronous."""
    tmpl, members = _report_target(target, ctx)
    if version.startswith(("VA ", "PO ")):
        vobj, vtyp = operand(version, ctx)
        if vtyp != "String":
            warn(ctx, f"Call Report version {version} is {vtyp}: {line}")
    elif re.fullmatch(r"[0-9A-Z_]{1,10}", version):
        vobj = (f'<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>{version}</LiteralString>'
                "</DSOBJLiteralItem></DSOBJLiteral>")
    else:
        raise BuildError(f"ER: Call Report version must be a version name, VA or PO operand: {line}")
    params = []
    for opnd, op, ref in maps:
        if ref not in members:
            raise BuildError(f"ER: {target} interconnect has no member {ref} "
                             f"(members: {', '.join(members) or 'none'}): {line}")
        item, mtype = members[ref]
        params.append((item, _param(item, mtype, opnd, op, ctx, f"{target}.{ref}", line)))
    head = _attrs([("toSectionID", 0), ("versionDesc", version), ("reportName", target), ("tmplName", tmpl),
                   ("flags", 1 if is_async else None)])
    return (f"<GBRRI {head}><VersionObj>{vobj}</VersionObj>" + "".join(p for _, p in sorted(params))
            + "</GBRRI>")


# --- criteria -------------------------------------------------------------------------------------------------------
def criteria(text: str, ctx: dict, line: str) -> tuple[str, str]:
    """'<opnd> <op> <opnd> [And|Or ...]' -> (CRE_NODE xml, ' description'). logicOp="OR" sits on the node left
    of the Or."""
    rest, nodes, desc = text.strip(), [], ""
    while rest:
        m = ER_COND.match(rest)
        if not m:
            raise BuildError(f"ER: cannot parse condition '{rest}' in: {line}")
        subj, styp = operand(m.group(1), ctx)
        pred, _ = operand(m.group(3), ctx)
        comp = ER_OPS[m.group(2)][0]
        nodes.append((m.group(4), styp or "String", comp, subj, pred))
        desc += f" {m.group(1)} {ER_OPS[m.group(2)][1]} {m.group(3)}" + (f" {m.group(4)}" if m.group(4) else "")
        rest = rest[m.end():]
        if m.group(4) and not rest:
            raise BuildError(f"ER: dangling {m.group(4)} in: {line}")
    body = "".join(
        f"<CRE_NODE {_attrs([('logicOp', 'OR' if lop == 'Or' else None), ('idEVDT', typ), ('eCompType', comp)])}>"
        f"<zSubject>{subj}</zSubject><zPredicate>{pred}</zPredicate></CRE_NODE>"
        for lop, typ, comp, subj, pred in nodes)
    return body, desc


def cre_header(view: str | None, body: str, now: dt.datetime) -> str:
    """Criteria header of an If/While (GBRCRIT) and of design data selection (RDASelect)."""
    return (f"<CRE_HEADER {_attrs([('szView', view)])} szLastChangeTime=\"{now:%H%M%S}\" "
            f'szLastChangeUser="CRITUSER">{body}'
            f'<et:ERPDate Year="{now.year - 1900}" Month="{now.month}" Day="{now.day}"/></CRE_HEADER>')


def _lit_int(n: int) -> str:
    return f'<DSOBJLiteral><DSOBJLiteralItem idEVDT="Int"><LiteralInt>{n}</LiteralInt></DSOBJLiteralItem></DSOBJLiteral>'


def _bc_text(tok: str, ctx: dict) -> str:
    """'BC F0006.MCU' -> 'BC <DD description> (F0006)' as the report design tool writes it in summary_text."""
    table, dd = tok[3:].split(".")
    d = lookup.dd_info(ctx["specs"], dd) if ctx.get("specs") is not None else None
    return f"BC {(d and d['description']) or dd} ({table})"


# Set User Selection (GBRSLBF 42): comparison and and/or arguments
SEL_CMP = {"<=": (0, "Less Than or Equal To"), ">=": (1, "Greater Than or Equal To"), "=": (2, "Equal To"),
           "<": (3, "Less Than"), ">": (4, "Greater Than"), "!=": (5, "Not Equal To")}
SEL_ANDOR = {"And": 0, "Or": 1, "None": 99}
SECTION_FUNCS = {"Suppress Section Write": 27, "Stop Section Processing": 28}


def _assignable(tok: str, ctx: dict) -> bool:
    """Literals, SV, CO, SL are read-only; BC only in applications."""
    return not tok.startswith(_READ_ONLY) and (not tok.startswith("BC ") or "fc" in ctx)


def split_args(text: str) -> list[str]:
    """Top-level comma split (quotes, parentheses and <...> values kept together)."""
    out, cur, depth, quote, angle = [], "", 0, False, False
    for ch in text:
        if ch == '"':
            quote = not quote
        elif not quote:
            depth += {"(": 1, ")": -1}.get(ch, 0)
            angle = True if ch == "<" else False if ch == ">" else angle
            if ch == "," and depth == 0 and not angle:
                out.append(cur.strip())
                cur = ""
                continue
        cur += ch
    return out + [cur.strip()] if cur.strip() or out else out


# grid functions of a parent/child control (first argument a parent/child control)
PC_SYSFUNCS = {72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 83, 84, 85, 86, 87, 88, 90, 91, 93, 95, 96, 99, 149, 150, 151,
               152, 199, 200, 230, 300, 301, 302, 303, 321, 328, 329, 410, 415, 454}


def sysfunc_variant(name: str, ctx: dict, nargs: int | None = None, pc: bool = False) -> dict | None:
    """Catalog entry of a system function for this product (APPL = form ER, UBE = everything else), the most used
    first; with nargs the variant of that arity when there is one."""
    product = "APPL" if "fc" in ctx else "UBE"
    vs = [v for v in catalog()["sysfuncs"].get(name, []) if product in v["products"]]
    vs.sort(key=lambda v: (v["id"] in PC_SYSFUNCS) != pc)
    return next((v for v in vs if nargs in v["arities"]), vs[0] if vs else None)


def sysfunc(name: str, argtext: str | None, ctx: dict, line: str) -> str:
    """Any system function of the catalog -> GBRSLBF eFuncType + DSOBJCollection (arguments in order)."""
    toks = split_args(argtext or "")
    v = sysfunc_variant(name, ctx, len(toks), bool(ctx.get("pc")) and toks[:1] in (["FC Grid"], ["FC Parent/Child"]))
    if v is None:
        other = "report" if "fc" in ctx else "application"
        raise BuildError(f"ER: system function {name} is only used in {other} event rules: {line}")
    if len(toks) not in v["arities"]:
        raise BuildError(f"ER: {name} takes {' or '.join(map(str, v['arities']))} argument(s), got {len(toks)}"
                         + (f" (e.g. {v['example']})" if v.get("example") else "") + f": {line}"
                         + (f"\n  note: {v['note']}" if v.get("note") else ""))
    parts = []
    for pos, tok in enumerate(toks):
        spec = v["args"][pos] if pos < len(v["args"]) else {"kinds": [], "values": {}}
        kind, _, ref = tok.partition(" ")
        if tok in spec["values"]:
            x = spec["values"][tok]
        elif tok.startswith("<") and tok in ER_SPECIAL:
            x = ER_SPECIAL[tok]
        elif tok.startswith("<"):
            raise BuildError(f"ER: {tok} is not a value of argument {pos + 1} of {name} "
                             f"(known: {', '.join(spec['values']) or 'none'}): {line}"
                             + (f"\n  note: {v['note']}" if v.get("note") else ""))
        elif kind == "FC" and "fc" in ctx and ref not in ctx["fc"]:
            objs = {**{k: o for k, (o, _) in ctx.get("pb", {}).items()},
                    **{k: o for k, (o, _) in ctx.get("sf", {}).items()},
                    **ctx.get("tabs", {}), **({"Grid": ctx["grid_oid"]} if ctx.get("grid_oid") else {}),
                    **({"Parent/Child": ctx["grid_oid"]} if ctx.get("pc") else {})}
            if ref not in objs:
                raise BuildError(f"ER: no control FC {ref} on form {ctx.get('form')} "
                                 f"(known: {', '.join([*ctx['fc'], *objs]) or 'none'})")
            x = f'<DSOBJFormControl idObject="{objs[ref]}"/>'
        elif kind == "HC" and "hc" in ctx:
            if ref not in ctx["hc"]:
                raise BuildError(f"ER: no hyper item HC {ref} (known: {', '.join(ctx['hc']) or 'none'})")
            x = f'<DSOBJHyperItem idObject="{ctx["hc"][ref][0]}"/>'
        elif kind == "TP" and "fc" in ctx:
            if ref not in ctx.get("tp", {}):
                raise BuildError(f"ER: no tab page TP {ref} (known: {', '.join(ctx.get('tp', {})) or 'none'})")
            x = f'<DSOBJTabPage idObject="{ctx["tp"][ref]}"/>'
        elif tok.startswith('"') and tok.endswith('"') and len(tok) > 1:
            x = expr_literal(tok[1:-1])
        elif re.fullmatch(ER_OPERAND, tok):
            x, _ = operand(tok, ctx)
        elif re.fullmatch(r"-?[\w.]+", tok):
            x = expr_literal(tok)
        else:
            raise BuildError(f"ER: cannot parse argument {pos + 1} '{tok}' of {name}: {line}")
        tag = re.match(r"<(\w+)", x).group(1)
        if tag == "DSOBJSpecialValue":
            tag += "#" + re.search(r'nType="(\d+)"', x).group(1)
        if spec["kinds"] and tag not in spec["kinds"]:
            warn(ctx, f"{name} argument {pos + 1} is {tag}; usual kinds are {', '.join(spec['kinds'])}: {line}")
        parts.append(x)
    summary = f"{name}({', '.join(toks)})" if toks else name
    return (f'<GBRSLBF eFuncType="{v["id"]}" summary_text={_qa(summary)}><DSOBJCollection>'
            + ("".join(parts) or "<DSOBJUndefined/>") + "</DSOBJCollection></GBRSLBF>")


MO_FUNCS = {"<Exist>": "0", "<Edit>": "1"}
MO_ITEMS = {"<First Image Item>": "1", "<First OLE Item>": "2", "<First Text Item>": "3"}


def media_object(argtext: str, ctx: dict, line: str) -> str:
    """Media Object Structures(GT<name>, [<Default Media Object>,] <Exist>|<Edit>, [<item>,] <flag>, <key>...)
    -> GBRSLBF 30000; stored as LiteralID 0, "<GT name>", LiteralInt -1, function, item, flag, keys."""
    toks = split_args(argtext)

    def lit(typ, tag, v):
        return (f'<DSOBJLiteral><DSOBJLiteralItem idEVDT="{typ}"><{tag}>{escape(v)}</{tag}>'
                "</DSOBJLiteralItem></DSOBJLiteral>")

    if not toks or not re.fullmatch(r"GT\w+", toks[0]):
        raise BuildError(f"ER: Media Object Structures needs the GT data structure first: {line}")
    gt, rest = toks[0], toks[1:]
    if rest[:2] == ["<MedObj Setup>", "<MedObj Setup>"]:
        keys = rest[2:]
        bad = next((t for t in keys if not re.fullmatch(ER_OPERAND, t)), None) if keys else "none"
        if bad:
            raise BuildError(f"ER: Media Object Structures needs the GT key operands (cannot parse '{bad}'): {line}")
        parts = [lit("ID", "LiteralID", "0"), lit("String", "LiteralString", gt), lit("String", "LiteralString", "0"),
                 lit("String", "LiteralString", "0")] + [operand(t, ctx)[0] for t in keys]
        return (f'<GBRSLBF eFuncType="30000" summary_text={_qa(f"Media Object Structures({argtext.strip()})")}>'
                f'<DSOBJCollection>{"".join(parts)}</DSOBJCollection></GBRSLBF>')
    if rest[:1] == ["<Default Media Object>"]:
        rest = rest[1:]
    if not rest or rest[0] not in MO_FUNCS:
        raise BuildError(f"ER: Media Object Structures function must be {' or '.join(MO_FUNCS)}, or "
                         f"<MedObj Setup>, <MedObj Setup> in a media_object_* event "
                         f"(got {rest[0] if rest else 'none'}): {line}")
    func, rest = rest[0], rest[1:]
    item = None
    if func == "<Edit>":
        item = "<First Text Item>"
        if rest and rest[0].startswith("<") and rest[0] in MO_ITEMS:
            item, rest = rest[0], rest[1:]
    if len(rest) < 2:
        raise BuildError(f"ER: Media Object Structures needs a flag variable and at least one key operand: {line}")
    bad = next((t for t in rest if not re.fullmatch(ER_OPERAND, t)), None)
    if bad:
        raise BuildError(f"ER: Media Object Structures cannot parse argument '{bad}': {line}")
    if not _assignable(rest[0], ctx):
        raise BuildError(f"ER: Media Object Structures flag must be a variable (VA ...): {line}")
    parts = [lit("ID", "LiteralID", "0"), lit("String", "LiteralString", gt), lit("Int", "LiteralInt", "-1"),
             lit("String", "LiteralString", MO_FUNCS[func]),
             lit("String", "LiteralString", MO_ITEMS[item]) if item else lit("Int", "LiteralInt", "-1")]
    parts += [operand(t, ctx)[0] for t in rest]
    summary = ", ".join([gt, "<Default Media Object>", func, *([item] if item else []), *rest])
    return (f'<GBRSLBF eFuncType="30000" summary_text={_qa(f"Media Object Structures({summary})")}>'
            f'<DSOBJCollection>{"".join(parts)}</DSOBJCollection></GBRSLBF>')


def _slbf(func: int, summary: str, args: str = "<DSOBJUndefined/>") -> str:
    return f'<GBRSLBF eFuncType="{func}" summary_text={_qa(summary)}><DSOBJCollection>{args}</DSOBJCollection></GBRSLBF>'


def compile_lines(lines: list[str], ctx: dict) -> list[str]:
    """Statement XML for each line (block structure checked)."""
    if isinstance(lines, str):
        lines = lines.splitlines()
    now = ctx.get("now") or dt.datetime.now()
    out, blocks = [], []
    for line in lines:
        if not isinstance(line, str):
            raise BuildError(f"ER: every line must be a string, got {line!r}")
        s = line.strip()
        if not s:
            continue
        out.append(_statement(s, line, ctx, blocks, now))
    if blocks:
        raise BuildError(f"ER: {blocks[-1]} without End {blocks[-1]}")
    return out


def _statement(s: str, line: str, ctx: dict, blocks: list, now: dt.datetime) -> str:
    if s == "<<statement>>":
        if "statement" not in ctx:
            raise BuildError("ER: <<statement>> is only valid in a patch with match")
        return ctx["statement"]
    if s.startswith("//"):
        if len(s) > COMMENT_MAX:
            raise BuildError(f"ER: comment longer than {COMMENT_MAX} characters ({len(s)}): {s}")
        return f"<GBRCOMMENT><text>{escape(s)}</text></GBRCOMMENT>"
    if s == "Else":
        if not blocks or blocks[-1] != "If":
            raise BuildError("ER: Else without If")
        return "<GBRElse/>"
    if s in ("End If", "End While"):
        kind = s[4:]
        if not blocks or blocks.pop() != kind:
            raise BuildError(f"ER: {s} without {kind}")
        return f"<GBREnd{kind}/>"
    if s.startswith(("If ", "While ")):
        kind, rest = s.split(" ", 1)
        body, desc = criteria(rest, ctx, line)
        wtype = ' type="WHILE"' if kind == "While" else ""
        blocks.append(kind)
        return f"<GBRCRIT lpszCritDesc={_qa(kind + desc)}{wtype}>{cre_header(ctx.get('view'), body, now)}</GBRCRIT>"
    if m := re.fullmatch(rf"Set User Selection\(\s*(BC \w+\.\w+)\s*,\s*(!=|<=|>=|=|<|>)\s*,\s*"
                         rf"({ER_OPERAND})\s*,\s*(And|Or|None)\s*\)", s):
        subj, styp = operand(m.group(1), ctx)
        val, vtyp = operand(m.group(3), ctx)
        if vtyp and vtyp != styp:
            warn(ctx, f"ER selects {styp} {m.group(1)} with {vtyp} {m.group(3)}: {line}")
        cnum, cword = SEL_CMP[m.group(2)]
        return _slbf(42, f"Set User Selection({_bc_text(m.group(1), ctx)}, <{cword}>, {m.group(3)}, <{m.group(4)}>)",
                     f"{subj}{_lit_int(cnum)}{val}{_lit_int(SEL_ANDOR[m.group(4)])}")
    if m := re.fullmatch(r"Set User Sequence\(\s*(BC \w+\.\w+)\s*,\s*(Ascending|Descending)\s*\)", s):
        subj, _ = operand(m.group(1), ctx)
        return _slbf(39, f"Set User Sequence({_bc_text(m.group(1), ctx)}, <{m.group(2)}>)",
                     f"{subj}{_lit_int(0 if m.group(2) == 'Ascending' else 1)}")
    if m := re.fullmatch(r"Set (Selection|Sequence) Append Flag\(\s*<?(Yes|No)>?\s*\)", s):
        return _slbf(44 if m.group(1) == "Selection" else 41, f"Set {m.group(1)} Append Flag( <{m.group(2)}>)",
                     '<DSOBJLiteral><DSOBJLiteralItem idEVDT="String"><LiteralString>'
                     f'{1 if m.group(2) == "Yes" else 2}</LiteralString></DSOBJLiteralItem></DSOBJLiteral>')
    if s in ("Clear User Selection", "Clear User Sequence"):
        return _slbf(43 if s.endswith("Selection") else 40, s if s.endswith("Selection") else s + " ")
    if m := re.fullmatch(r"(Hide|Show) (R[CV]) (\w+)", s):
        x, _ = operand(f"{m.group(2)} {m.group(3)}", ctx)
        sep = ", " if m.group(2) == "RV" else ""
        return _slbf(32 if m.group(1) == "Hide" else 33, f"{m.group(1)} Object({m.group(2)} {m.group(3)}{sep})", x)
    if s in SECTION_FUNCS:
        return _slbf(SECTION_FUNCS[s], s)
    if m := re.fullmatch(r"Do Custom Section\(RS (.+)\)", s):
        if m.group(1) not in ctx.get("rs", {}):
            raise BuildError(f"ER: no conditional section titled '{m.group(1)}' (known: {sorted(ctx.get('rs', {}))})")
        return _slbf(29, s, f'<DSOBJReportSection idSection="{ctx["rs"][m.group(1)]}"/>')
    if m := re.fullmatch(r"(F\w+)\.SelectAll\(\)", s):
        return select_all(m.group(1), ctx)
    if m := re.fullmatch(rf"(F\w+)\.({'|'.join(FILE_IO_OPS)})\((\d*)\)\s*(.*)", s):
        if not m.group(3) and m.group(2) != "Insert":
            raise BuildError(f"ER: {m.group(2)} needs an index id: {line}")
        return table_io(m.group(2), m.group(1), int(m.group(3) or 1), _maps(m.group(4), "<-|->|=", line), ctx, line)
    if m := re.fullmatch(r"Call Report\(\s*(R\w+)\s*,\s*(VA \w+|PO \w+|\w+)\s*(,\s*Async\s*)?\)\s*(.*)", s):
        maps = _maps(m.group(4), "->|<-|<>", line) if m.group(4) else []
        return report_call(m.group(1), m.group(2), bool(m.group(3)), maps, ctx, line)
    if m := re.fullmatch(r"Press Button\(HC (\w+)\)", s):
        if m.group(1) not in ctx.get("hc", {}):
            raise BuildError(f"ER: no hyper item HC {m.group(1)} (known: {', '.join(ctx.get('hc', {})) or 'none'})")
        oid, label = ctx["hc"][m.group(1)]
        return _slbf(18, f"Press Button(HC {label})", f'<DSOBJHyperItem idObject="{oid}"/>')
    if m := re.fullmatch(r"Press Button\(PB (\w+)\)", s):
        if m.group(1) not in ctx.get("pb", {}):
            raise BuildError(f"ER: no push button PB {m.group(1)} (known: {', '.join(ctx.get('pb', {})) or 'none'})")
        oid, label = ctx["pb"][m.group(1)]
        return _slbf(18, f"Press Button(FC {label})", f'<DSOBJFormControl idObject="{oid}"/>')
    if m := re.fullmatch(r"(Notify Child|Hide Subform|Show Subform)\(FC (\w+)\)"
                         r"|Trigger Default Child Action\(FC (\w+),\s*<Subform Find>\)", s):
        name = m.group(2) or m.group(3)
        if name not in ctx.get("sf", {}):
            raise BuildError(f"ER: no subform FC {name} (known: {', '.join(ctx.get('sf', {})) or 'none'})")
        oid = ctx["sf"][name][0]
        func = {"Notify Child": 289, "Hide Subform": 282, "Show Subform": 283}.get(m.group(1), 290)
        extra = '<DSOBJSpecialValue nType="10027"/>' if func == 290 else ""
        return _slbf(func, s, f'<DSOBJFormControl idObject="{oid}"/>{extra}')
    if s in ("Notify Parent", "Update Parent") and ctx.get("subform"):
        return _slbf(285 if s == "Notify Parent" else 284, s)
    if s == "Suppress Default Visual Assist Form" and "hc" in ctx:
        return _slbf(130, s)
    if m := re.fullmatch(r"Call Form\(\s*(P\w+)\s*,\s*(W\w+)\s*(?:,\s*(\w+)\s*)?\)\s*(.*)", s):
        if "call_form" not in ctx:
            raise BuildError(f"ER: Call Form is only valid in an application: {line}")
        maps = _maps(m.group(4), "->|<-|<>", line) if m.group(4) else []
        return ctx["call_form"](m.group(1), m.group(2), m.group(3), maps, ctx, line)
    if m := re.fullmatch(r"(\w+)\((D\w+)\)\s*(.*)", s):
        return bsfn_call(m.group(1), m.group(2), _maps(m.group(3), "->|<-|<>", line), ctx, line)
    if m := re.fullmatch(r"Media Object Structures\((.*)\)", s):
        return media_object(m.group(1), ctx, line)
    if m := re.fullmatch(r"Set Grid Cell Icon\((.*)\)", s):
        toks = split_args(m.group(1))
        if "bf" not in ctx:
            raise BuildError(f"ER: Set Grid Cell Icon only runs in a client-only named event rule: {line}")
        if len(toks) != 2 or not re.fullmatch(r"[\w.-]+\.(gif|png|bmp|jpg)", toks[0], re.I):
            raise BuildError(f"ER: Set Grid Cell Icon(<image file>.gif|png, <tooltip>) expected: {line}")
        tip = expr_literal(toks[1][1:-1]) if toks[1].startswith('"') else operand(toks[1], ctx)[0]
        return _slbf(452, s, f"{expr_literal(toks[0])}{tip}")
    if (m := re.fullmatch(r"([A-Z][^()=\"]*?)\s*(?:\((.*)\))?", s)) and sysfunc_variant(m.group(1), ctx):
        return sysfunc(m.group(1), m.group(2), ctx, line)
    if (m := re.fullmatch(rf"({ER_OPERAND})\s*=\s*(.+)", s)) and not re.fullmatch(ER_OPERAND, m.group(2).strip()):
        if not _assignable(m.group(1), ctx):
            raise BuildError(f"ER: cannot assign to {m.group(1)}: {line}")
        to, ttyp = operand(m.group(1), ctx)
        x, text, rtype = expression(m.group(2), ctx, line)
        if rtype and ttyp and rtype != ttyp and {rtype, ttyp} - {"MathNumeric", "Int", "ID", "Char", "String"}:
            warn(ctx, f"ER assigns a {rtype} expression to {ttyp}: {s}")
        return (f"<GBRASSIGN typeEVDT={_qa(ttyp)} textString={_qa(f'{m.group(1)} = {text}')}>"
                f"<ObjTo>{to}</ObjTo><ObjFrom><DSOBJExpression idEVDT={_qa(ttyp)}>"
                f'<DSOBJExpressionHeader text={_qa(text)} name="Expression has no name">{x}'
                "</DSOBJExpressionHeader></DSOBJExpression></ObjFrom></GBRASSIGN>")
    if m := re.fullmatch(rf"({ER_OPERAND})\s*=\s*({ER_OPERAND})", s):
        if not _assignable(m.group(1), ctx):
            raise BuildError(f"ER: cannot assign to {m.group(1)}: {line}")
        to, ttyp = operand(m.group(1), ctx)
        frm, ftyp = operand(m.group(2), ctx)
        if ftyp and ftyp != ttyp:
            warn(ctx, f"ER assigns {ftyp} to {ttyp}: {s}")
        return (f"<GBRASSIGN typeEVDT={_qa(ttyp)} textString={_qa(s)}><ObjTo>{to}</ObjTo>"
                f"<ObjFrom>{frm}</ObjFrom></GBRASSIGN>")
    name = re.match(r"[^(=]*", s).group(0).strip()
    near = difflib.get_close_matches(name, list(catalog()["sysfuncs"]), 3, 0.75)
    raise BuildError(f"ER: cannot parse line: {line}"
                     + (f" (system function? close names: {', '.join(near)})" if near else ""))


_ZERO_ROW = r'"0"|0|<Zero>|<Null>'


def grid_lint(lines: list[str]) -> list[str]:
    """Grid loop mistakes in the lines of one application event: GB <col> read after Get Grid Row without Copy
    Grid Row To Grid Buffer in between, and Get Grid Row of row 0 (grid rows are numbered from 1)."""
    warns, fetched, copied, gb_warned = [], False, False, False
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("//"):
            continue
        if m := re.fullmatch(r"Get Grid Row\(\s*[^,]+,\s*(.+?)\s*\)", s):
            fetched, copied = True, False
            row = m.group(1)
            if re.fullmatch(_ZERO_ROW, row):
                warns.append(f"{s}: grid rows are numbered from 1 - row 0 is no row")
            elif re.fullmatch(r"VA \w+", row):
                prev = next((p.strip() for p in reversed(lines[:i])
                             if re.match(rf"{re.escape(row)}\s*=(?!=)", p.strip())), None)
                if prev and re.fullmatch(rf"{re.escape(row)}\s*=\s*(?:{_ZERO_ROW})", prev):
                    warns.append(f"{s}: {row} is 0 here ({prev}) - grid rows are numbered from 1, start the "
                                 f'counter at "1" and loop While {row} <= the Get Max Grid Rows count')
            continue
        if s.startswith(("Copy Grid Row To Grid Buffer", "Insert Grid Buffer Row")):
            copied = True
            continue
        if not fetched or copied or gb_warned:
            continue
        for g in re.finditer(r"\bGB \w+", s):
            if (g.start() == 0 and re.match(r"\s*=(?!=)", s[g.end():])) or re.match(r"\s*<-", s[g.end():]):
                continue
            warns.append(f"{s}: reads {g.group(0)} after Get Grid Row without Copy Grid Row To Grid Buffer - "
                         f"Get Grid Row only makes the row current, read GC {g.group(0)[3:]} (or copy the row "
                         "to the grid buffer first)")
            gb_warned = True
            break
    return warns


def variable_xml(idx: int, v: dict, wstyle: int, prefix: str | None, where: str,
                 specs=None) -> tuple[str, str, str]:
    """(name, DSOBJVariable xml, type) of a variable definition {"name", "dd", "datatype", "size"}; datatype and
    size default to the data dictionary item's."""
    name = str(v.get("name") or "")
    if prefix and not re.fullmatch(rf"{prefix}\w{{1,28}}", name):
        raise BuildError(f"{where}: variable {name!r} must be named {prefix}<name>")
    if not v.get("dd"):
        raise BuildError(f"{where}: variable {name} needs dd (data dictionary alias)")
    d = lookup.dd_info(specs, str(v["dd"])) if specs is not None and (
        not v.get("datatype") or v.get("size") is None) else None
    typ = T.er_type(v.get("datatype") or v.get("type")) or (d and d["type"])
    if typ is None:
        raise BuildError(f"{where}: variable {name}: datatype one of {', '.join(T.ER_TYPES)}")
    size = v.get("size")
    if size is None and d and d["length"]:
        size = d["length"]
    if size is None:
        size = {T.CHAR: 1, T.DATE: 6}.get(typ)
    if not isinstance(size, int):
        raise BuildError(f"{where}: variable {name} needs size (data dictionary length)")
    return name, (f'<DSOBJVariable idVariable="{idx}" szDict="{v["dd"]}" wStyle="{wstyle}" '
                  f'dataType="{typ}" size="{size}"/>'), typ


def gbr_vars(xml: str) -> dict[str, tuple[str, str]]:
    """{variable name: (DSOBJVariable xml, data type)} of the GBRVAR declarations in a GBRSPEC."""
    out = {}
    for m in re.finditer(r'<GBRVAR szVariableName="([^"]+)"[^>]*>(<DSOBJVariable [^>]*/>)', xml):
        name = m.group(1).replace("&amp;", "&").replace("&quot;", '"')
        out[name] = (m.group(2), re.search(r'dataType="([^"]*)"', m.group(2)).group(1))
    return out
