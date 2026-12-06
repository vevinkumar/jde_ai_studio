"""Checks of an Orchestrator Studio import zip before it goes to the Studio.

Errors stop an import; warnings are worth a look. The rules are listed in docs/orchestration-guide.md.
"""
from __future__ import annotations

import re

from .reader import DIRS, groovy_sources, load

GROOVY_MAX, GROOVY_WARN = 24575, 22000     # characters of one script as escaped in the XML
OMW_RE = re.compile(r"(ORC|SRE|RUL|XRF|WLS|SCH)_\d{10}[A-Z]{0,4}")
STYLE = [(re.compile(r"\?:"), "Elvis operator ?: (use if/else)"),
         (re.compile(r"/\*"), "/* */ block comment (use // line comments)"),
         (re.compile(r"\$\{[^}]*\?[^}]*:[^}]*\}"), "ternary inside a GString (use + concatenation)")]


def lint(data: bytes, version: str = "v3") -> dict:
    """{'errors': [...], 'warnings': [...], 'objects': [{type, name, omw, file}]} for a zip (bytes)."""
    return lint_model(load(data), version)


def objects(z: dict) -> list:
    out = []
    for kind, key in (("ORCH", "orchestrations"), ("SREQ", "service_requests"), ("RULE", "rules")):
        out += [{"type": kind, "name": x["name"], "omw": x["omw"], "file": x["file"]} for x in z[key]]
    return out


def lint_model(z: dict, version: str = "v3") -> dict:
    errors, warnings = [], []
    entries = set(z["entries"])
    for e in z["entries"]:
        if not e.startswith(DIRS):
            warnings.append(f"{e}: outside Orchestrations/, ServiceRequests/ and Rules/ (ignored by the Studio import)")
    for d in DIRS:
        if any(e.startswith(d) and e != d for e in entries) and d not in entries:
            errors.append(f"zip has no directory entry {d} (the Studio import expects it)")
    if not (z["orchestrations"] or z["service_requests"] or z["rules"]):
        errors.append("zip holds no orchestration, service request or rule")
    srs = {s["name"]: s for s in z["service_requests"]}
    rules = {r["name"]: r for r in z["rules"]}
    orchs = {o["name"] for o in z["orchestrations"]}
    for o in z["other"]:
        warnings.append(f"{o['file']}: root <{o['root']}> not checked")
    for r in z["rules"]:
        if r["omw"] and not OMW_RE.fullmatch(r["omw"]):
            warnings.append(f"{r['name']}: OMW name {r['omw']} does not look like RUL_YYMMDD####CUST")
        if not r["conditions"]:
            errors.append(f"{r['name']}: rule without conditions")
    for s in z["service_requests"]:
        if s["omw"] and not OMW_RE.fullmatch(s["omw"]):
            warnings.append(f"{s['name']}: OMW name {s['omw']} does not look like SRE_YYMMDD####CUST")
        for st in s["steps"]:
            conds = st.get("conditions") or []
            if any(c["operator"] == "LIST" for c in conds):
                if not st["include_empty"]:
                    errors.append(f"{s['name']}: a LIST condition needs Include Empty Query Values on "
                                  "(otherwise the request fails at run time)")
                blank = [c["column"] for c in conds if c["operator"] != "LIST" and
                         (not c["values"] or any(not v for v in c["values"]))]
                if blank:
                    errors.append(f"{s['name']}: blank condition value in a request with a LIST: {', '.join(blank)}")
    for name, raw in z["raw"].items():
        for g in groovy_sources(raw):
            if len(g) > GROOVY_MAX:
                errors.append(f"{name}: Groovy script of {len(g)} characters in the XML (more than {GROOVY_MAX}: "
                              "the Studio may import its default script instead)")
            elif len(g) > GROOVY_WARN:
                warnings.append(f"{name}: Groovy script of {len(g)} characters in the XML (keep it under ~22,000)")
            ents = sorted(set(re.findall(r"&(gt|quot|apos|#\d+|#x[0-9a-fA-F]+);", g)))
            if ents:
                warnings.append(f"{name}: Groovy escapes {', '.join('&' + x + ';' for x in ents)} "
                                "(the Studio escapes only &amp; and &lt;)")
            style = [msg for rx, msg in STYLE if rx.search(g)]
            if style:
                warnings.append(f"{name}: Groovy constructs the Studio may refuse to save: {'; '.join(style)}")
    for o in z["orchestrations"]:
        _orchestration(o, version, srs, rules, orchs, errors, warnings)
    return {"errors": errors, "warnings": warnings, "objects": objects(z)}


def _orchestration(o, version, srs, rules, orchs, errors, warnings) -> None:
    if o["omw"] and not OMW_RE.fullmatch(o["omw"]):
        warnings.append(f"{o['name']}: OMW name {o['omw']} does not look like ORC_YYMMDD####CUST")
    if version and o["version"] != version:
        errors.append(f"{o['name']}: version {o['version'] or '(none)'}, expected {version} (the Studio asks to "
                      "override on import)")
    if o["output_script"]:
        errors.append(f"{o['name']}: orchestration-level Output Manipulation (groovyOutputScript): discovery "
                      "only sees step output mappings; shape the response in a Groovy step")
    inputs = {i["name"] for i in o["inputs"]}
    seen: dict = {}
    last = next((st["name"] for st in reversed(o["steps"]) if not st["nested"]), "")
    for st in o["steps"]:
        fed = {t["output"] for t in st["transformations"]}
        if st["type"] == "Rule":
            r = rules.get(st["name"])
            if r is None:
                warnings.append(f"{o['name']}: rule {st['name']} ({st['omw']}) is not in the zip (it must exist in "
                                "the target environment)")
                continue
            if st["omw"] and r["omw"] and st["omw"] != r["omw"]:
                errors.append(f"{o['name']}: rule step {st['name']} references {st['omw']}, the zip has {r['omw']}")
            for c in r["conditions"]:
                if c["variable"] in fed:
                    continue
                msg = f"{o['name']}: rule {st['name']} tests {c['variable']}, which no transformation of the step feeds"
                if c["variable"] in inputs:
                    warnings.append(msg + " (it relies on the orchestration input of that name)")
                else:
                    errors.append(msg)
            continue
        if st["type"] == "Orchestration":
            if st["name"] not in orchs:
                warnings.append(f"{o['name']}: step {st['name']} ({st['omw']}) calls an orchestration that is not "
                                "in the zip (it must exist in the target environment)")
            continue
        sr = srs.get(st["name"])
        sr_outs = [v for sst in (sr or {}).get("steps", []) for v in sst.get("outputs", [])]
        for v in dict.fromkeys(st["outputs"] + st["arrays"] + sr_outs):
            if v in inputs:
                msg = (f"{o['name']}: step {st['name']} output {v} repeats the orchestration input {v} "
                       "(one variable namespace: it overwrites the input)")
                if st["name"] == last and not st["nested"]:
                    warnings.append(msg + "; harmless only because no later step reads it")
                else:
                    errors.append(msg)
        for out in dict.fromkeys(st["outputs"] + st["arrays"]):
            if out in seen and not st["nested"]:
                errors.append(f"{o['name']}: output {out} mapped by {seen[out]} and {st['name']}")
            if not st["nested"]:
                seen.setdefault(out, st["name"])
        if sr is None:
            warnings.append(f"{o['name']}: step {st['name']} ({st['omw']}) is not in the zip (it must exist in "
                            "the target environment)")
            continue
        if st["omw"] and sr["omw"] and st["omw"] != sr["omw"]:
            errors.append(f"{o['name']}: step {st['name']} references {st['omw']}, the zip has {sr['omw']}")
        for sst in sr["steps"]:
            for c in sst.get("conditions", []):
                for v in c["values"]:
                    for var in re.findall(r"\$\{[^}]+\}", v):
                        if var not in fed:
                            errors.append(f"{o['name']}: {st['name']} condition {c['column']} uses {var}, "
                                          "which no transformation of the step feeds")
                if c["operator"] == "LIST" and c["list_column"] and c["list_column"] not in fed:
                    errors.append(f"{o['name']}: {st['name']} LIST {c['column']} needs a transformation to "
                                  f"{c['list_column']} (otherwise the request fails at run time)")
