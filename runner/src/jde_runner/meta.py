"""Metadata lookups: data dictionary, user defined codes, object librarian, OMW projects, cross reference."""
from __future__ import annotations

import re

from .kernel import EVDT, ColRef, Condition
from .query import Reader

DD_LABELS = {
    "DTAI": "alias", "OWDI": "c_name", "OWTP": "data_type", "DTAT": "dd_type", "DTAS": "size",
    "DTAD": "decimals", "CDEC": "display_decimals", "CLAS": "class", "RLS": "release", "PDTA": "parent_item",
    "ARRN": "array_elements", "DVAL": "default_value", "LR": "justify", "UPER": "uppercase_only",
    "ALBK": "allow_blank", "OWER": "edit_rule", "OER1": "edit_rule_parm1", "OER2": "edit_rule_parm2",
    "OWDR": "display_rule", "ODR1": "display_rule_parm", "NNIX": "next_number_index",
    "NSY": "next_number_system", "SFMN": "search_form", "BFEN": "edit_function", "BFDN": "display_function",
    "CNTT": "control_type", "SCFG": "row_security", "AUIN": "auto_include", "UPMJ": "updated"}
OBJECT_STATUS_COLS = ["PATHCD", "MKEY", "USER", "DM", "STCE", "RLS", "MODCMT", "UPMJ", "UPMT"]
VERSION_COLS = ["VERS", "JD", "USER", "VCD", "VED", "EXCL", "CHKOUTSTS", "CHKOUTDAT", "MKEY", "VRSAVAIL"]
PROJECT_OBJECT_COLS = ["OMWOBJID", "OMWOT", "PATHCD", "OMWUSER", "OMWMKEY", "OMWCHS", "OMWOST", "OMWCRTDT",
                       "UPMJ", "UPMT"]
# Cross-reference detail kinds that name text, constants or variables rather than objects.
XREF_NOT_OBJECTS = {"NAME", "CONST", "VAR", "DTAN"}


OBJECT_TYPES = ("TBLE", "BSVW", "APPL", "UBE", "BSFN", "DSTR")
CUSTOM = ("55", "56", "57", "58", "59")


class Meta:
    def __init__(self, reader: Reader):
        self.r = reader

    def find_objects(self, text: str, kind: str = "TBLE", max_items: int = 30) -> dict:
        """Objects of one type whose name or description contains every word of text (case-insensitive)."""
        if kind not in OBJECT_TYPES:
            raise ValueError(f"type must be one of {', '.join(OBJECT_TYPES)}")
        words = [w.casefold() for w in re.findall(r"[A-Za-z0-9]+", text)]
        if not words:
            raise ValueError("text needs at least one word")
        layout = self.r.layout("F9860", None)
        refs = [ColRef("F9860", 0, a, layout[a].type) for a in ("OBNM", "MD", "SY")]
        only = Condition(ColRef("F9860", 0, "FUNO", layout["FUNO"].type), "=", kind)
        hits = []
        for name, desc, sy in self.r.backend.select("F9860", False, [[only]], refs, None):
            hay = f"{name} {desc}".casefold()
            if all(w in hay for w in words):
                hits.append({"object": name, "description": desc, "system_code": sy})
        custom = lambda h: h["object"][1:3] in CUSTOM or h["system_code"] in CUSTOM
        hits.sort(key=lambda h: (custom(h), len(h["description"]), h["object"]))
        return {"search": text, "type": kind, "count": len(hits), "truncated": len(hits) > max_items,
                "items": hits[:max_items]}

    def dd_item(self, item: str) -> dict:
        found = self.r.rows("F9210", [("DTAI", "=", item)], max_rows=1)
        if not found:
            return {"item": item, "found": False}
        out = {"found": True}
        out.update({DD_LABELS[k]: v for k, v in found[0].items() if k in DD_LABELS})
        if out.get("data_type", "").isdigit():
            out["data_type"] = EVDT.get(int(out["data_type"]), out["data_type"])
        out["texts"] = [{k: v for k, v in t.items() if k != "DTAI"}
                        for t in self.r.rows("F9202", [("DTAI", "=", item)])]
        glossary = self.r.backend.glossary(item)
        if glossary:
            out["glossary"] = glossary
        if out.get("edit_rule") == "UDC":
            out["udc"] = f"{out.get('edit_rule_parm1', '')}/{out.get('edit_rule_parm2', '')}"
        return out

    def udc(self, system_code: str, record_type: str, codes: list[str] | None = None) -> dict:
        key = [("SY", "=", system_code), ("RT", "=", record_type)]
        header = self.r.rows("F0004", key, max_rows=1)
        values = self.r.rows("F0005", key, cols=["KY", "DL01", "DL02", "SPHD", "HRDC"])
        for v in values:
            v["KY"] = v.get("KY", "").strip()
        if codes:
            wanted = {c.strip() for c in codes}
            values = [v for v in values if v["KY"] in wanted]
        return {"udc": f"{system_code}/{record_type}", "header": header[0] if header else None,
                "count": len(values), "values": values}

    def object(self, name: str, versions: bool = False) -> dict:
        lib = self.r.rows("F9860", [("OBNM", "=", name)], max_rows=1)
        out = {"object": name, "librarian": lib[0] if lib else None,
               "status": self.r.rows("F9861", [("OBNM", "=", name)], cols=OBJECT_STATUS_COLS)}
        if versions:
            out["versions"] = self.r.rows("F983051", [("PID", "=", name)], cols=VERSION_COLS)
        return out

    def project(self, project: str) -> dict:
        header = self.r.rows("F98220", [("OMWPRJID", "=", project)], max_rows=1)
        objects = self.r.rows("F98222", [("OMWPRJID", "=", project)], cols=PROJECT_OBJECT_COLS)
        return {"project": project, "header": header[0] if header else None, "count": len(objects),
                "objects": objects}

    def where_used(self, name: str, kind: str = "object", uses: bool = False, max_items: int = 100) -> dict:
        def capped(items: list) -> dict:
            return {"count": len(items), "truncated": len(items) > max_items, "items": items[:max_items]}

        if kind == "object" and uses:
            rows = self.r.rows("F980011", [("OBNM", "=", name)])
            components: dict[str, set] = {}
            detail: dict[tuple[str, str], set] = {}
            for r in rows:
                if not r.get("FDNM") and r.get("ATRP"):
                    components.setdefault(r["ATRP"], set()).add(r.get("OBJP", ""))
                elif r.get("FDNM") and r.get("ATRS") and r["ATRS"] not in XREF_NOT_OBJECTS:
                    detail.setdefault((r["FDNM"], r["ATRS"]), set()).add(r.get("OBJP") or r.get("ATRP", ""))
            return {"object": name, "direction": "uses",
                    "components": {k: sorted(v - {""}) for k, v in sorted(components.items())},
                    "references": [{"object": o, "how": how, "where": sorted(w - {""})}
                                   for (o, how), w in sorted(detail.items())]}
        if kind == "object":
            users: dict[tuple[str, str], dict] = {}
            for r in self.r.rows("F980011", [("OBJP", "=", name)]):
                if r.get("OBNM") and r["OBNM"] != name:
                    users.setdefault((r.get("FUNO", ""), r["OBNM"]), {"how": set(), "where": set()})["how"].add(
                        r.get("ATRP", ""))
            for r in self.r.rows("F980011", [("FDNM", "=", name)]):
                if r.get("OBNM") and r["OBNM"] != name:
                    u = users.setdefault((r.get("FUNO", ""), r["OBNM"]), {"how": set(), "where": set()})
                    u["how"].add(r.get("ATRS", ""))
                    if r.get("OBJP"):
                        u["where"].add(r["OBJP"])
            items = [{"object": o, "type": t, "how": sorted(v["how"] - {""}), "where": sorted(v["where"])}
                     for (t, o), v in sorted(users.items())]
            return {"object": name, "direction": "used_by", **capped(items)}
        if kind == "data_item":
            rows = self.r.rows("F980021", [("DTAN", "=", name)])
        elif kind == "function":
            rows = self.r.rows("F980021", [("FCTNM", "=", name), ("ATRP", "=", "BSFN")])
        else:
            raise ValueError(f"unknown kind {kind!r}")
        found: dict[str, dict] = {}
        for r in rows:
            u = found.setdefault(r["OBNM"], {"how": set(), "where": set()})
            u["how"].add(" ".join(x for x in (r.get("OBJP"), r.get("ATRP")) if x))
            where = " ".join(x for x in (r.get("FMT"), r.get("DL01")) if x)
            if where:
                u["where"].add(where)
        items = [{"object": o, "how": sorted(v["how"] - {""}), "where": sorted(v["where"])}
                 for o, v in sorted(found.items())]
        result = {kind: name, "direction": "used_by", **capped(items)}
        if kind == "function":
            result["defined_in"] = self.r.rows("F9862", [("FCTNM", "=", name)], cols=["OBNM", "MD", "DSTNM"])
        return result
