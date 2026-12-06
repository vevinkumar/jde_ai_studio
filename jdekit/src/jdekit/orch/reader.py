"""Read an Orchestrator Studio import zip into a plain model (orchestrations, service requests, rules)."""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile

DIRS = ("Orchestrations/", "ServiceRequests/", "Rules/")
STEP_TAGS = ("orchestrationSteps", "trueActions", "falseActions")
# Condition operator codes of data requests and their names.
OPERATORS = {"0": "EQUAL", "1": "NOT_EQUAL", "11": "BETWEEN", "12": "LIST", "16": "LESS_EQUAL",
             "18": "GREATER_EQUAL"}
MAX_ENTRIES = 500
MAX_TOTAL_BYTES = 50_000_000


class ZipFormatError(ValueError):
    """The bytes are not a readable Orchestrator Studio zip."""


def _text(e, path: str, default: str = "") -> str:
    v = e.findtext(path)
    return default if v is None else v.strip()


def _parse_xml(name: str, raw: str):
    if re.search(r"<!(DOCTYPE|ENTITY)", raw):
        raise ZipFormatError(f"{name}: document type declarations are not allowed")
    try:
        return ET.fromstring(raw.encode("utf-8"))
    except ET.ParseError as e:
        raise ZipFormatError(f"{name}: not well-formed XML ({e})") from None


def load(data: bytes) -> dict:
    """{'entries', 'orchestrations', 'service_requests', 'rules', 'other', 'raw': {entry: xml text}}"""
    if not isinstance(data, (bytes, bytearray)):
        raise ZipFormatError("the zip must be bytes")
    out = {"entries": [], "orchestrations": [], "service_requests": [], "rules": [], "other": [], "raw": {}}
    try:
        z = zipfile.ZipFile(io.BytesIO(bytes(data)))
    except zipfile.BadZipFile as e:
        raise ZipFormatError(f"not a zip file ({e})") from None
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ZipFormatError(f"{len(infos)} entries (at most {MAX_ENTRIES})")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise ZipFormatError(f"more than {MAX_TOTAL_BYTES} bytes uncompressed")
        for info in infos:
            n = info.filename
            out["entries"].append(n)
            if n.endswith("/") or not n.lower().endswith(".xml"):
                continue
            raw = z.read(info).decode("utf-8-sig")
            root = _parse_xml(n, raw)
            out["raw"][n] = raw
            if root.tag == "Orchestration":
                out["orchestrations"].append(_orchestration(n, root))
            elif root.tag == "ServiceRequest":
                out["service_requests"].append(_service_request(n, root))
            elif root.tag == "Rule":
                out["rules"].append(_rule(n, root))
            else:
                out["other"].append({"file": n, "root": root.tag, "name": _text(root, "name"),
                                     "omw": _text(root, "omwObjectName")})
    return out


def _step_outputs(om, scalars: list, arrays: list) -> None:
    """Mapped output names under a step's <outputMappings>: scalars and array (grid) names. Grid columns are not
    orchestration variables and are skipped."""
    for c in om:
        if c.tag == "gridOutputMappings":
            continue
        if c.tag == "formOutputMappings" and c.find("gridOutputMappings") is not None:
            if _text(c, "name"):
                arrays.append(_text(c, "name"))
        elif c.tag == "outputMappings" and _text(c, "name"):
            scalars.append(_text(c, "name"))
        _step_outputs(c, scalars, arrays)


def _orchestration(n: str, root) -> dict:
    steps = []
    top = set(root.findall("orchestrationSteps/orchestrationSteps"))
    for s in root.iter():
        if s.tag not in STEP_TAGS or s.find("name") is None:
            continue
        outs, arrays = [], []
        if s.find("outputMappings") is not None:
            _step_outputs(s.find("outputMappings"), outs, arrays)
        steps.append({"name": _text(s, "name"), "omw": _text(s, "omwObjectName"), "type": s.get("type", ""),
                      "subtype": s.get("subType", ""), "iterate_over": s.get("iterateOver", ""),
                      "nested": s not in top, "raw_output": _text(s, "includeRawOutput") == "true",
                      "transformations": [{"input": t.get("input", ""), "output": t.get("output", ""),
                                           "default": t.get("defaultValue", "")}
                                          for t in s.findall("transformations/transformations")],
                      "outputs": outs, "arrays": arrays})
    gos = root.find(".//groovyOutputScript")
    return {"file": n, "name": _text(root, "name"), "omw": _text(root, "omwObjectName"),
            "version": _text(root, "version"), "description": _text(root, "shortDesc"),
            "inputs": [{"name": _text(i, "name"), "type": i.get("type", ""), "required": i.get("required") == "true"}
                       for i in root.findall("inputTypes/inputTypes")],
            "steps": steps, "output_script": bool(gos is not None and (gos.text or "").strip())}


def _service_request(n: str, root) -> dict:
    steps = []
    for s in root.findall("serviceRequestSteps/serviceRequestSteps"):
        kind = s.get("type", "")
        st = {"kind": kind}
        if s.find("groovyMethod") is not None:
            st.update(language=_text(s, "scriptLanguage"), script_length=len(s.findtext("groovyMethod") or ""),
                      inputs=[a.get("name", "") for a in s.findall("attributesToSet/attributesToSet")],
                      outputs=[o.get("variableName", "") for o in s.findall("outputs/outputs")],
                      array=_text(s, "array/name") or _text(s, "array"))
        dr = s.find("dataRequest")
        if dr is not None:
            conds = []
            for c in dr.iter("condition"):
                if c.find("controlId") is None:
                    continue
                op = _text(c, "operator")
                conds.append({"column": _text(c, "controlId"),
                              "operator": _text(c, "operatorString") or OPERATORS.get(op, op),
                              "values": [_text(v, "content") for v in c.iter("value") if v.find("content") is not None],
                              "array": _text(c, "arrayName"), "list_column": _text(c, "columnName")})
            st.update(target=_text(dr, "targetName"), target_type=_text(dr, "targetType"),
                      service=_text(dr, "dataServiceType"), conditions=conds,
                      include_empty=_text(dr, "includeEmptyQueryValues") == "true",
                      max_page_size=_text(dr, "maxPageSize"))
        if kind == "formRequest":
            st.update(form=s.get("appOID", ""), version=_text(s, "version"),
                      inputs=[_text(f, "input") for f in s.findall("formActions/formActions")
                              if f.get("type") == "input"],
                      return_ids=_text(s, "returnControlIDs"))
        if s.find("functionName") is not None:
            st.update(object=_text(s, "objectName"), function=_text(s, "functionName"),
                      dstr=_text(s, "dataStructureName"),
                      inputs=[_text(b, "name") for b in s.findall("bsfnInputs/bsfnInputs")],
                      outputs=[_text(b, "variable") for b in s.findall("bsfnReturnControls/bsfnReturnControls")])
        if kind == "batch":
            st.update(report=_text(s, "launchUBERequest/reportName"),
                      version=_text(s, "launchUBERequest/reportVersion"))
        steps.append(st)
    return {"file": n, "name": _text(root, "name"), "omw": _text(root, "omwObjectName"),
            "description": _text(root, "shortDesc"), "steps": steps}


def _rule(n: str, root) -> dict:
    conds = []
    for c in root.findall("conditions/conditions"):
        v2 = c.find("value2")
        conds.append({"variable": _text(c, "value1/value"), "operator": c.get("operator", ""),
                      "type": c.get("type", ""), "value": _text(c, "value2/value"),
                      "literal": v2 is not None and v2.get("literalValue") == "true"})
    return {"file": n, "name": _text(root, "name"), "omw": _text(root, "omwObjectName"),
            "match": root.get("matchType", ""), "description": _text(root, "shortDesc"), "conditions": conds}


def groovy_sources(raw: str) -> list:
    """<groovyMethod> bodies as they stand in the XML (escaped): the length Studio's import limit applies to."""
    return re.findall(r"<groovyMethod>(.*?)</groovyMethod>", raw, re.S)


def inspect(data: bytes) -> dict:
    """Entries, orchestrations (inputs, steps, mapped outputs), service requests and rules of a zip."""
    z = load(data)
    return {k: v for k, v in z.items() if k != "raw"}
