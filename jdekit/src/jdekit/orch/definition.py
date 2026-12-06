"""Check an orchestration definition (a JSON object) and fill its defaults.

check(definition) returns the normalised definition or raises DefinitionError listing every problem. The format
is described by definition_help() in help.py.
"""
from __future__ import annotations

import copy
import re
import time

from .xmlgen import OPS

STUDIO_VERSION = "9.2.26.1"
ORCH_VERSION = "v3"
AGG_FUNCS = {"SUM", "COUNT", "COUNT_DISTINCT", "MIN", "MAX", "AVG"}
SYSTEM_SOURCES = {"User Id"}
STEP_TYPES = ("groovy", "data", "bsfn", "form", "report", "rule", "orchestration", "existing")
BSFN_TYPES = ("String", "Numeric", "Date - yyyyMMdd")      # Studio input types of BSFN data structure members
FORM_ACTIONS = ("SetControlValue", "SetQBEValue", "SetComboByValue")
RULE_OPS = {"=": "String", "!=": "String", ">": "Numeric"}  # rule operators and their default value types
SUB_TYPES = ("DATA_REQUEST", "CUSTOM", "FORM_REQUEST", "CONNECTOR", "REPORT")
MAIN_RE = re.compile(r"HashMap<String,\s*Object>\s+main\s*\(\s*OrchestrationAttributes\s+\w+\s*,\s*HashMap")
NAME_RE = r"[A-Za-z0-9_]{1,50}"
VAR_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
COL_RE = re.compile(r"[A-Z][A-Z0-9]{2,9}\.[A-Z][A-Z0-9#$]{0,9}(_desc)?")
OMW_PREFIX = {"rule": "RUL", "orchestration": "ORC"}         # other step types: SRE
OMW_PATTERN = r"_\d{10}[A-Z]{0,4}"
DEFAULT_OMW_SUFFIX = "CUST"


class DefinitionError(ValueError):
    """The definition cannot be built; the message lists every problem, one per line."""


def _names(v, what: str, errs: list) -> list:
    if not isinstance(v, list) or not all(isinstance(x, str) and VAR_RE.fullmatch(x) for x in v):
        errs.append(f"{what}: a list of names (letters, digits, _; starting with a letter)")
        return []
    return v


def _col(c, what: str, errs: list) -> bool:
    if not isinstance(c, str) or not COL_RE.fullmatch(c):
        errs.append(f"{what}: column {c!r} must be TABLE.ALIAS (e.g. F0101.AN8)")
        return False
    return True


def check(definition: dict, timestamp: float | None = None) -> dict:
    """Validate a definition and fill defaults; raises DefinitionError with every problem found."""
    if not isinstance(definition, dict):
        raise DefinitionError("the definition must be a JSON object")
    return _Checker(copy.deepcopy(definition), timestamp).run()


class _Checker:
    def __init__(self, definition: dict, timestamp: float | None):
        self.src = definition
        self.errs: list = []
        self.stamp = time.strftime("%y%m%d", time.gmtime(timestamp if timestamp is not None else time.time()))
        self.steps: list = []          # every step in order, nested ones included
        self.names: set = set()
        self.omws: set = set()
        self.built: dict = {}          # name -> step, for steps built by this definition
        self.known: set = set()        # valid sources of 'in'
        self.variables: dict = {}      # variable -> what defines it
        self.arrays: dict = {}         # Groovy array name -> columns
        self.raw_used: set = set()
        self.raw_ok: set = set()       # steps whose raw output can be read with '<step>.output'

    def need(self, obj: dict, key: str, what: str, pattern: str | None = None) -> str:
        v = obj.get(key)
        if not isinstance(v, str) or not v.strip() or (pattern and not re.fullmatch(pattern, v.strip())):
            self.errs.append(f"{what}: '{key}' missing or invalid" + (f" (expected {pattern})" if pattern else ""))
            return ""
        return v.strip()

    def run(self) -> dict:
        d = dict(self.src)
        d["name"] = self.need(d, "name", "orchestration", NAME_RE)
        d["short"] = self.need(d, "short", "orchestration")
        d.setdefault("product_code", "55")
        d.setdefault("version", ORCH_VERSION)
        d.setdefault("studio_version", STUDIO_VERSION)
        d.setdefault("omw_suffix", DEFAULT_OMW_SUFFIX)
        if not re.fullmatch(r"[A-Z]{0,4}", str(d["omw_suffix"])):
            self.errs.append("orchestration: 'omw_suffix' must be 0-4 capital letters")
            d["omw_suffix"] = DEFAULT_OMW_SUFFIX
        if not re.fullmatch(r"\d{2}", str(d["product_code"])):
            self.errs.append("orchestration: 'product_code' must be a two-digit system code")
        self.suffix = d["omw_suffix"]
        self.seq = {"ORC": 9000, "SRE": 9000, "RUL": 9000}
        if d.get("omw"):
            d["omw"] = self.need(d, "omw", "orchestration", "ORC" + OMW_PATTERN)
            self.omws.add(d["omw"])
        else:
            d["omw"] = None
        ins = []
        for i in d.get("inputs", []) or []:
            i = {"name": i} if isinstance(i, str) else dict(i) if isinstance(i, dict) else {"name": i}
            if not VAR_RE.fullmatch(str(i.get("name", ""))):
                self.errs.append(f"orchestration input {i.get('name')!r}: letters, digits, _")
            i.setdefault("type", "String")
            i.setdefault("required", False)
            ins.append(i)
        d["inputs"] = ins
        self.known = {i["name"] for i in ins} | SYSTEM_SOURCES | set(d.get("extra_sources", []) or [])
        self.variables = {i["name"]: "orchestration input" for i in ins}
        raw_srcs = d.get("steps") or []
        if not raw_srcs:
            self.errs.append("orchestration: no steps")
        d["steps"] = self.many(raw_srcs, "", 0)
        for s in self.steps:
            s["raw"] = s["name"] in self.raw_used or bool(s.get("raw"))
        self.assign_omw(d)
        mapped = [s for s in self.steps if s.get("map")]
        if len(mapped) > 1:
            self.errs.append('only one step can have "map": true (its outputs are the orchestration response)')
        d["map_step"] = mapped[0] if mapped else next((s for s in reversed(d["steps"]) if s["type"] == "groovy"), None)
        if d["map_step"] is not None and d["map_step"]["type"] != "groovy":
            self.errs.append(f"step {d['map_step']['name']}: only a Groovy step's outputs can be mapped")
        if d["map_step"] is None:
            self.errs.append("no Groovy step to map the orchestration outputs from (shape the response in a "
                             "Groovy step)")
        d["all_steps"] = self.steps
        m = d["map_step"]
        outputs = set(m["out"] + ([m["array"]["name"]] if m.get("array") else [])) if m else set()
        d["outputs"] = sorted(outputs)
        d["tests"] = check_tests(d.get("tests", []), {i["name"] for i in ins}, outputs, self.errs)
        if self.errs:
            raise DefinitionError("\n".join(self.errs))
        return d

    def placeholder(self, prefix: str) -> str:
        while True:
            self.seq[prefix] += 1
            name = f"{prefix}_{self.stamp}{self.seq[prefix]:04d}{self.suffix}"
            if name not in self.omws:
                self.omws.add(name)
                return name

    def assign_omw(self, d: dict) -> None:
        """Placeholder OMW names for new objects without one (the Studio numbers new objects itself)."""
        if not d["omw"]:
            d["omw"] = self.placeholder("ORC")
        for s in self.steps:
            if s["omw"]:
                continue
            if s["type"] == "existing" and s["name"] in self.built:
                s["omw"] = self.built[s["name"]]["omw"] or ""
            if not s["omw"]:
                s["omw"] = self.placeholder(OMW_PREFIX.get(s["type"], "SRE"))
        for s in self.steps:     # 'existing' steps that call a step built later in the list
            if s["type"] == "existing" and s["name"] in self.built:
                s["omw"] = self.built[s["name"]]["omw"]

    def many(self, srcs, label: str, depth: int) -> list:
        if not isinstance(srcs, list):
            self.errs.append(f"{label or 'steps'}: a list of steps")
            return []
        return [x for x in (self.one(s, f"{label}{k}", depth) for k, s in enumerate(srcs, 1)) if x is not None]

    def one(self, s, label: str, depth: int):
        errs = self.errs
        if not isinstance(s, dict):
            errs.append(f"step {label}: an object")
            return None
        s = dict(s)
        kind = s.get("type")
        what = f"step {label} ({s.get('name', '?')})"
        if kind not in STEP_TYPES:
            errs.append(f"{what}: type must be one of {', '.join(STEP_TYPES)}")
            return None
        s["name"] = self.need(s, "name", what, NAME_RE)
        prefix = OMW_PREFIX.get(kind, "SRE")
        if s.get("omw") or kind == "orchestration" or (kind == "existing" and s["name"] not in self.built):
            s["omw"] = self.need(s, "omw", what, prefix + OMW_PATTERN)
        else:
            s["omw"] = None
        prev = self.built.get(s["name"])
        if kind == "existing" and prev is not None:
            if s["omw"] and prev["omw"] and prev["omw"] != s["omw"]:
                errs.append(f"{what}: {s['name']} is built in this definition as {prev['omw']}")
            if prev["type"] in ("rule", "orchestration"):
                errs.append(f"{what}: 'existing' reuses service requests only")
            s.setdefault("sub_type", prev.get("sub_type", ""))
        else:
            if s["name"] and s["name"] in self.names:
                errs.append(f"{what}: name used twice (to call a service request again, use type 'existing')")
            if s["omw"] and s["omw"] in self.omws:
                errs.append(f"{what}: OMW name {s['omw']} used twice")
            self.names.add(s["name"])
            if s["omw"]:
                self.omws.add(s["omw"])
            if kind != "existing":
                self.built[s["name"]] = s
        s.setdefault("in", {})
        s.setdefault("out", [])
        s.setdefault("defaults", {})
        s["product_code"] = s.get("product_code", self.src.get("product_code", "55"))
        s["studio_version"] = self.src.get("studio_version", STUDIO_VERSION)
        s["step_id"] = len(self.steps) + 1
        s["depth"] = depth
        self.steps.append(s)
        if not isinstance(s["in"], dict) or not all(isinstance(v, str) for v in s["in"].values()):
            errs.append(f"{what}: 'in' must map target -> source (strings)")
            s["in"] = {}
        if not isinstance(s["defaults"], dict):
            errs.append(f"{what}: 'defaults' must map input -> value")
            s["defaults"] = {}
        s["out"] = _names(s["out"], f"{what} out", errs)
        self.check_sources(s, what)
        getattr(self, "step_" + kind)(s, what, label, depth)
        s.setdefault("raw", False)
        outs = s["out"] + ([s["array"]["name"]] if s.get("array") else []) + list(s.get("returns") or {})
        for v in outs:
            if v in self.variables:
                errs.append(f"{what}: output {v} repeats the {self.variables[v]} {v} (one variable namespace)")
            self.variables.setdefault(v, f"output of {s['name']}")
        self.known.update(outs)
        if s.get("array"):
            self.arrays[s["array"]["name"]] = list(s["array"]["columns"])
        if kind not in ("groovy", "rule"):
            self.raw_ok.add(s["name"])
        return s

    def check_sources(self, s: dict, what: str) -> None:
        # a data step may name its LIST column transformations in 'in' itself
        cols = {str(w[2].get("column")) for w in s.get("where") or []
                if isinstance(w, list) and len(w) == 3 and w[1] == "LIST" and isinstance(w[2], dict)}
        if s.get("iterate"):
            if s["iterate"] not in self.arrays:
                self.errs.append(f"{what}: iterate: no earlier Groovy step returns the array {s['iterate']!r}")
            else:
                cols |= set(self.arrays[s["iterate"]])
        for target, src in s["in"].items():
            if src.startswith("="):
                continue
            if src.endswith(".output"):
                if src[:-7] not in self.raw_ok:
                    self.errs.append(f"{what}: {target} <- {src}: no earlier data, form, bsfn, report, orchestration "
                                     f"or existing step {src[:-7]}")
                self.raw_used.add(src[:-7])
            elif src not in self.known and src not in cols:
                self.errs.append(f"{what}: {target} <- {src}: not an orchestration input or an earlier step output"
                                 + (f" or a column of {s['iterate']}" if s.get("iterate") else "")
                                 + " (literal values start with '=')")

    # -- step types ---------------------------------------------------------------------------------------------
    def step_groovy(self, s, what, label, depth):
        errs = self.errs
        s["sub_type"] = "CUSTOM"
        s["short"] = self.need(s, "short", what)
        script = s.get("script")
        if not isinstance(script, str) or not script.strip():
            errs.append(f"{what}: 'script' (the Groovy source text) is missing")
            s["script"] = ""
        elif not MAIN_RE.search(script):
            errs.append(f"{what}: the script has no 'HashMap<String, Object> main(OrchestrationAttributes orchAttr, "
                        "HashMap inputMap)' (the custom request entry point)")
        for t in s["in"]:
            if not VAR_RE.fullmatch(t):
                errs.append(f"{what}: input {t!r} must be a plain name")
        extra = set(s["defaults"]) - set(s["in"])
        if extra:
            errs.append(f"{what}: defaults for names that are not inputs: {sorted(extra)}")
        arr = s.get("array")
        if arr:
            if not isinstance(arr, dict) or not isinstance(arr.get("name"), str):
                errs.append(f"{what}: array must be {{'name': ..., 'columns': [...]}}")
                s["array"] = None
            else:
                cols = list(arr.get("columns") or [])
                _names([arr["name"]] + cols, f"{what} array", errs)
                if not cols:
                    errs.append(f"{what}: array {arr['name']} has no columns")
                s["array"] = {"name": arr["name"], "columns": cols}

    def step_data(self, s, what, label, depth):
        errs = self.errs
        s["sub_type"] = "DATA_REQUEST"
        s["short"] = self.need(s, "short", what)
        s["table"] = self.need(s, "table", what, r"[FV][0-9A-Z]{3,9}")
        s.setdefault("target_type", "view" if s["table"].startswith("V") else "table")
        s.setdefault("service", "BROWSE")
        s.setdefault("include_empty", False)
        s.setdefault("max_rows", 1000)
        if s["service"] not in ("BROWSE", "AGGREGATION"):
            errs.append(f"{what}: service must be BROWSE or AGGREGATION")
        if not isinstance(s["max_rows"], int) or isinstance(s["max_rows"], bool) or s["max_rows"] < 1:
            errs.append(f"{what}: max_rows must be a positive integer")
        if s["out"] or s.get("array"):
            errs.append(f"{what}: a data step has no named outputs; read '{s['name']}.output' in a later Groovy step")
            s["out"], s["array"] = [], None
        used, where = set(), []
        for c in s.get("where", []) or []:
            if not (isinstance(c, list) and len(c) == 3):
                errs.append(f"{what}: where item {c!r} must be [column, operator, values]")
                continue
            col, op, vals = c
            _col(col, what, errs)
            if op not in OPS:
                errs.append(f"{what}: operator {op!r} is not one of {', '.join(sorted(OPS))}")
                continue
            if op == "LIST":
                if not (isinstance(vals, dict) and vals.get("array") and vals.get("column")):
                    errs.append(f"{what}: LIST {col} needs {{'array': <Groovy array>, 'column': <array column>}}")
                    continue
                a = self.arrays.get(vals["array"])
                if a is None:
                    errs.append(f"{what}: LIST {col}: no earlier Groovy step returns the array {vals['array']}")
                elif vals["column"] not in a:
                    errs.append(f"{what}: LIST {col}: array {vals['array']} has no column {vals['column']}")
                s["in"].setdefault(vals["column"], vals["column"])     # the LIST column transformation
                s["include_empty"] = True
            else:
                if not (isinstance(vals, list) and vals and all(isinstance(v, str) and v for v in vals)):
                    errs.append(f"{what}: {col} {op} needs a list of non-blank values")
                    continue
                if (op == "BETWEEN" and len(vals) != 2) or (op != "BETWEEN" and len(vals) != 1):
                    errs.append(f"{what}: {col} {op}: {'two values' if op == 'BETWEEN' else 'one value'}")
                for v in vals:
                    used.update(re.findall(r"\$\{[^}]+\}", v))
            where.append([col, op, vals])
        s["where"] = where
        fed = {t for t in s["in"] if t.startswith("${")}
        if used - fed:
            errs.append(f"{what}: conditions use {sorted(used - fed)} but 'in' does not feed them")
        if fed - used:
            errs.append(f"{what}: 'in' feeds {sorted(fed - used)} that no condition uses")
        s["return"] = list(s.get("return") or [])
        for r in s["return"]:
            _col(r, what, errs)
        if s["service"] == "AGGREGATION":
            a = dict(s.get("aggregation") or {})
            a["sum"] = list(a.get("sum") or [])
            a["agg"] = list(a.get("agg") or [])
            for c in a["sum"]:
                _col(c, what, errs)
            for p in a["agg"]:
                if not (isinstance(p, list) and len(p) == 2 and p[1] in AGG_FUNCS):
                    errs.append(f"{what}: agg item {p!r} must be [column, {'|'.join(sorted(AGG_FUNCS))}]")
                else:
                    _col(p[0], what, errs)
            groups = []
            for g in a.get("group", []) or []:
                if isinstance(g, str):
                    groups.append({"column": g, "description": False})
                elif isinstance(g, list) and len(g) == 2:
                    groups.append({"column": g[0], "description": bool(g[1])})
                else:
                    errs.append(f"{what}: group item {g!r} must be a column or [column, description]")
            for g in groups:
                _col(g["column"], what, errs)
            a["group"] = groups
            order = []
            for o in a.get("order", []) or []:
                o = {"column": o} if isinstance(o, str) else dict(o) if isinstance(o, dict) else {}
                if not o.get("column"):
                    errs.append(f"{what}: order items are a column or {{column, aggregation, direction}}")
                    continue
                if o.get("direction", "DESC") not in ("ASC", "DESC"):
                    errs.append(f"{what}: order direction must be ASC or DESC")
                order.append(o)
            a["order"] = order
            if not (a["sum"] or a["agg"]):
                errs.append(f"{what}: an AGGREGATION needs 'sum' or 'agg' columns")
            s["aggregation"] = a
        elif s.get("aggregation"):
            errs.append(f"{what}: 'aggregation' needs service AGGREGATION")
        if any(c[1] == "LIST" for c in where) and not all(c[1] == "LIST" or all(v for v in c[2]) for c in where):
            errs.append(f"{what}: a request with a LIST cannot have blank condition values")

    def step_existing(self, s, what, label, depth):
        prev = self.built.get(s["name"])
        if prev is not None:
            s["sub_type"] = s.get("sub_type") or prev.get("sub_type", "")
            for _, op, vals in prev.get("where") or []:       # a data request called again keeps its LIST feeds
                if op == "LIST":
                    s["in"].setdefault(vals["column"], vals["column"])
            return
        s["sub_type"] = self.need(s, "sub_type", what, "|".join(SUB_TYPES))

    def step_bsfn(self, s, what, label, depth):
        errs = self.errs
        s["sub_type"] = "CUSTOM"
        s["short"] = self.need(s, "short", what)
        s["object"] = self.need(s, "object", what, r"[A-Z][A-Z0-9]{2,9}")
        s["function"] = self.need(s, "function", what, r"[A-Za-z_][A-Za-z0-9_]{0,59}")
        s["dstr"] = self.need(s, "dstr", what, r"D[A-Z0-9]{2,9}")
        mem = {}
        members = s.get("members")
        if not isinstance(members, dict) or not members:
            errs.append(f"{what}: 'members' {{member: [controlId, type]}} missing (every data structure member)")
            members = {}
        for m, v in members.items():
            if not (isinstance(v, list) and len(v) == 2 and isinstance(v[0], int) and not isinstance(v[0], bool)
                    and v[0] > 0 and v[1] in BSFN_TYPES):
                errs.append(f"{what}: member {m}: [controlId, {' | '.join(BSFN_TYPES)}]")
            else:
                mem[m] = v
        s["members"] = mem
        bad = [t for t in s["in"] if t not in mem]
        if bad and mem:
            errs.append(f"{what}: 'in' feeds {bad}, which are not data structure members in 'members'")
        rets = s.get("returns") or {}
        if not isinstance(rets, dict) or not all(isinstance(v, str) for v in rets.values()):
            errs.append(f"{what}: 'returns' maps output variable -> data structure member")
            rets = {}
        _names(list(rets), f"{what} returns", errs)
        for v, m in rets.items():
            if mem and m not in mem:
                errs.append(f"{what}: returns {v} <- {m}: not a member in 'members'")
        s["returns"] = rets
        if s["out"] or s["defaults"]:
            errs.append(f"{what}: a bsfn step's outputs are its 'returns' (literal inputs: '=value' in 'in')")
            s["out"] = []

    def step_form(self, s, what, label, depth):
        errs = self.errs
        s["sub_type"] = "FORM_REQUEST"
        s["short"] = self.need(s, "short", what)
        s["form"] = self.need(s, "form", what, r"P[A-Z0-9]{2,9}_W[A-Z0-9]{2,10}")
        s.setdefault("version", "")
        s.setdefault("title", s["form"])
        s.setdefault("max_rows", 100)
        s.setdefault("bypass_er", True)
        if not re.fullmatch(r"[A-Z0-9_]{0,10}", str(s["version"])):
            errs.append(f"{what}: version {s['version']!r} (e.g. ZJDE0001; '' for the default)")
        if not isinstance(s["max_rows"], int) or isinstance(s["max_rows"], bool) or s["max_rows"] < 1:
            errs.append(f"{what}: max_rows must be a positive integer")
        fields = []
        raw_fields = s.get("fields") or {}
        if not isinstance(raw_fields, dict):
            errs.append(f"{what}: 'fields' maps control ID -> variable")
            raw_fields = {}
        for c, v in raw_fields.items():
            if isinstance(v, str):
                var, act = v, None
            elif isinstance(v, list) and len(v) == 2:
                var, act = v
            else:
                var, act = None, None
            act = act or ("SetQBEValue" if "[" in c else "SetControlValue")
            if not re.fullmatch(r"\d+|\d+\[\d+\]", c):
                errs.append(f"{what}: field {c!r}: a control ID (54) or a grid column QBE (1[19])")
            elif not (isinstance(var, str) and VAR_RE.fullmatch(var)):
                errs.append(f"{what}: field {c}: a variable name, or [variable, action]")
            elif act not in FORM_ACTIONS:
                errs.append(f"{what}: field {c}: action {act!r} is not one of {', '.join(FORM_ACTIONS)}")
            else:
                fields.append([c, var, act])
        s["fields"] = fields
        bad = set(s["in"]) - {f[1] for f in fields}
        if bad:
            errs.append(f"{what}: 'in' feeds {sorted(bad)}, which are not field variables")
        acts = []
        for a in s.get("actions") or []:
            if isinstance(a, (int, str)) and not isinstance(a, bool):
                c, t = a, f"Button {a}"
            elif isinstance(a, list) and len(a) == 2:
                c, t = a
            else:
                c, t = None, None
            if not re.fullmatch(r"\d+", str(c)):
                errs.append(f"{what}: action {a!r}: a button control ID (15) or [ID, title]")
            else:
                acts.append([str(c), str(t)])
        s["actions"] = acts
        ret = s.get("return") or {}
        if not isinstance(ret, dict):
            ret = {}
        head = [str(x) for x in ret.get("header", [])]
        grid = [str(x) for x in ret.get("grid", [])]
        if not all(re.fullmatch(r"\d+", x) for x in head + grid + [str(ret.get("grid_id", 1))]):
            errs.append(f"{what}: return: control IDs (numbers)")
        s["return_ids"] = "|".join(head + ([f"{ret.get('grid_id', 1)}[{','.join(grid)}]"] if grid else []))
        if not s["return_ids"]:
            errs.append(f"{what}: 'return': {{'header': [control IDs], 'grid': [column IDs]}} (what the form returns)")
        if s["out"] or s["defaults"]:
            errs.append(f"{what}: a form step has no named outputs; read '{s['name']}.output' in a later Groovy step")
            s["out"] = []

    def step_report(self, s, what, label, depth):
        errs = self.errs
        s["sub_type"] = "REPORT"
        s["short"] = self.need(s, "short", what)
        s["report"] = self.need(s, "report", what, r"R[A-Z0-9]{2,9}")
        s["version"] = self.need(s, "version", what, r"[A-Z0-9_]{1,10}")
        s.setdefault("queue", "")
        s.setdefault("fire_and_forget", True)
        s.setdefault("version_variable", "")
        s.setdefault("jde_log", False)
        s.setdefault("jde_debug_log", False)
        s.setdefault("logging_level", 0)
        if s["logging_level"] not in range(7) or isinstance(s["logging_level"], bool):
            errs.append(f"{what}: 'logging_level' is the UBE log level 0-6, not {s['logging_level']!r}")
        bad = set(s["in"]) - ({s["version_variable"]} if s["version_variable"] else set())
        if bad:
            errs.append(f"{what}: a report step takes only its 'version_variable' as input, not {sorted(bad)}")
        if s["out"] or s["defaults"]:
            errs.append(f"{what}: a report step has no named outputs; read '{s['name']}.output' in a later step")
            s["out"] = []

    def step_rule(self, s, what, label, depth):
        errs = self.errs
        s["short"] = self.need(s, "short", what)
        s.setdefault("match", "all")
        if s["match"] not in ("all", "any"):
            errs.append(f"{what}: match must be all or any")
        when = []
        for c in s.get("when") or []:
            if not (isinstance(c, list) and len(c) in (3, 4) and all(isinstance(x, str) for x in c)):
                errs.append(f"{what}: when item {c!r} must be [variable, operator, value] (+ type)")
                continue
            var, op, value = c[:3]
            typ = c[3] if len(c) == 4 else RULE_OPS.get(op, "String")
            if var not in s["in"]:
                errs.append(f"{what}: when {var}: rule variables come from 'in' ({var} is not fed)")
            if op not in RULE_OPS:
                errs.append(f"{what}: when {var}: operator {op!r} is not one of {', '.join(RULE_OPS)}")
            if typ not in ("String", "Numeric") or (value == "" and typ != "String"):
                errs.append(f"{what}: when {var}: type String or Numeric (a blank value is String)")
            when.append([var, op, value, typ])
        if not when:
            errs.append(f"{what}: 'when': [[variable, operator, value]]")
        s["when"] = when
        if s["out"] or s["defaults"]:
            errs.append(f"{what}: a rule has no outputs")
            s["out"] = []
        s["then"] = self.many(s.get("then") or [], f"{label}.then.", depth + 1)
        s["else"] = self.many(s.get("else") or [], f"{label}.else.", depth + 1)
        if not (s["then"] or s["else"]):
            errs.append(f"{what}: 'then' and 'else' are both empty")

    def step_orchestration(self, s, what, label, depth):
        if s["defaults"]:
            self.errs.append(f"{what}: literal inputs are '=value' in 'in'")


def check_tests(tests, inputs: set, outputs: set, errs: list) -> list:
    """Test cases: [{"name", "in": {input: value}, "expect": {output: value}, "status": "SUCCESS"}]. An expected
    value is the exact value, "~regex" (full match), or for an array {"count": n} / {"min_count": n}."""
    if not isinstance(tests, list):
        errs.append("tests: a list of {name, in, expect}")
        return []
    out, seen = [], set()
    for k, t in enumerate(tests, 1):
        what = f"test {k} ({t.get('name', '?') if isinstance(t, dict) else '?'})"
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not t["name"].strip():
            errs.append(f"{what}: needs a name")
            continue
        t = {"in": {}, "expect": {}, "status": "SUCCESS", **t}
        if t["name"] in seen:
            errs.append(f"{what}: name used twice")
        seen.add(t["name"])
        if not isinstance(t["in"], dict) or not all(isinstance(v, (str, int, float, bool)) for v in t["in"].values()):
            errs.append(f"{what}: 'in' maps orchestration inputs to values")
        else:
            extra = set(t["in"]) - inputs
            if extra:
                errs.append(f"{what}: {sorted(extra)} are not orchestration inputs ({sorted(inputs)})")
        if not isinstance(t["expect"], dict):
            errs.append(f"{what}: 'expect' maps outputs to expected values")
            continue
        extra = {x for x in t["expect"] if not x.startswith("jde__")} - outputs
        if extra:
            errs.append(f"{what}: {sorted(extra)} are not orchestration outputs ({sorted(outputs)})")
        for key, v in t["expect"].items():
            if isinstance(v, dict) and not (set(v) <= {"count", "min_count"} and v
                                            and all(isinstance(n, int) and n >= 0 for n in v.values())):
                errs.append(f"{what}: {key}: an array check is {{'count': n}} or {{'min_count': n}}")
            elif isinstance(v, str) and v.startswith("~"):
                try:
                    re.compile(v[1:])
                except re.error as e:
                    errs.append(f"{what}: {key}: bad regex {v[1:]!r}: {e}")
        out.append(t)
    return out
