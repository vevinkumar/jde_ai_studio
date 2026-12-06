"""Describing, comparing and validating objects and artifacts with jdekit (shared by the build and read tools)."""
from __future__ import annotations

import json

from .. import kit
from .base import ToolContext, ToolFailure

MAX_RESULT = 50_000          # characters of one tool result; longer texts are cut and say so
ORCH_KIND = "orch"


def is_version_kind(kind: str) -> bool:
    return kind.endswith("_version")


def jsonable(value):
    """Round-trip through JSON so that the value can be stored and sent (bytes and sets become text)."""
    return json.loads(json.dumps(value, default=lambda o: o.hex() if isinstance(o, bytes) else str(o)))


def filter_lines(text: str, needle: str, context: int = 3) -> str:
    """Lines that contain needle (case-insensitive) with `context` lines around them."""
    lines = text.splitlines()
    n = needle.lower()
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if n in line.lower():
            keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    out, last = [], -2
    for i in sorted(keep):
        if i != last + 1 and out:
            out.append("...")
        out.append(lines[i])
        last = i
    return "\n".join(out) if out else f"(no line contains {needle!r})"


def filter_value(value, needle: str):
    """Apply filter_lines to every multi-line text and every list of text lines inside value."""
    if isinstance(value, str):
        return filter_lines(value, needle) if "\n" in value else value
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value) and len(value) > 20:
        return filter_lines("\n".join(value), needle).splitlines()
    if isinstance(value, list):
        return [filter_value(v, needle) for v in value]
    if isinstance(value, dict):
        return {k: filter_value(v, needle) for k, v in value.items()}
    return value


def fit(result: dict, limit: int = MAX_RESULT) -> dict:
    """Cut the longest texts of result until its JSON fits in limit characters."""
    size = len(json.dumps(result, ensure_ascii=False))
    if size <= limit:
        return result
    result = json.loads(json.dumps(result, ensure_ascii=False))
    cut: list[str] = []
    for _ in range(50):
        path, longest = _longest_text(result)
        if path is None:
            break
        over = len(json.dumps(result, ensure_ascii=False)) - limit
        if over <= 0:
            break
        keep = max(200, len(longest) - over - 200)
        _set(result, path, longest[:keep] + f"\n[... cut: {len(longest)} characters in total]")
        cut.append(".".join(str(p) for p in path))
    result["truncated"] = f"{', '.join(cut)} cut to fit; use find to see specific lines"
    return result


def _longest_text(value, path=()):
    best_path, best = None, ""
    if isinstance(value, str):
        return path, value
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else []
    for k, v in items:
        p, t = _longest_text(v, path + (k,))
        if p is not None and len(t) > len(best):
            best_path, best = p, t
    return best_path, best


def _set(root, path, value) -> None:
    for p in path[:-1]:
        root = root[p]
    root[path[-1]] = value


def normalize_validation(report) -> dict:
    if not isinstance(report, dict):
        return {"ok": None, "errors": [], "warnings": [], "info": [f"no validation report ({report!r})"]}
    out = {"ok": report.get("ok"), "errors": list(report.get("errors") or []),
           "warnings": list(report.get("warnings") or []), "info": list(report.get("info") or [])}
    for k, v in report.items():
        if k not in out:
            out[k] = v
    return jsonable(out)


def validate(kind: str, data: bytes, specs) -> dict:
    """jdekit validation (orchestrations: jdekit.orch.lint); a missing validator is reported, not raised."""
    try:
        if kind == ORCH_KIND:
            return normalize_validation(kit.orch().lint(data))
        return normalize_validation(kit.api().validate(data, specs))
    except kit.KitUnavailable as e:
        return {"ok": None, "errors": [], "warnings": [], "info": [f"not validated: {e}"]}
    except Exception as e:  # noqa: BLE001  (a validator fault must not lose the artifact)
        return {"ok": False, "errors": [f"the validator failed: {type(e).__name__}: {e}"], "warnings": [],
                "info": []}


def describe(kind: str, data: bytes) -> dict:
    """Summary and event rules of a PAR (orchestrations: jdekit.orch.inspect)."""
    try:
        if kind == ORCH_KIND:
            return jsonable(kit.orch().inspect(data))
        return jsonable(kit.api().describe(data))
    except kit.KitUnavailable as e:
        return {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"error": f"cannot describe it: {type(e).__name__}: {e}"}


def current_export(ctx: ToolContext, obj: str, otype: str | None, pathcode: str | None = None) -> dict:
    """The object's current specs from the runner, or ToolFailure with the reason."""
    from .specs import SpecError
    try:
        return ctx.specs.export(obj, otype, pathcode)
    except SpecError as e:
        raise ToolFailure(str(e)) from None


def compare_with_current(ctx: ToolContext, art: dict, data: bytes) -> dict:
    """{"current": {...} or None, "diff": text, "note": ...} of an artifact against the object as it is now."""
    if art["kind"] == ORCH_KIND:
        return {"current": None, "diff": "", "note": "orchestrations are compared in the Orchestrator Studio"}
    if is_version_kind(art["kind"]):
        return {"current": None, "diff": "", "note": "version specs are not compared; the summary lists them"}
    if "jde_spec_export" not in ctx.runner_tools:
        return {"current": None, "diff": "", "note": "not compared: the runner offers no spec export"}
    try:
        cur = current_export(ctx, art["object"], art.get("omw_type") or None)
    except ToolFailure as e:
        return {"current": None, "diff": "", "note": f"new object, or no current specs: {e}"}
    try:
        text = kit.api().diff(cur["par"], data)
    except kit.KitUnavailable as e:
        return {"current": _export_meta(cur), "diff": "", "note": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"current": _export_meta(cur), "diff": "", "note": f"cannot compare: {type(e).__name__}: {e}"}
    return {"current": _export_meta(cur), "diff": text if isinstance(text, str) else json.dumps(jsonable(text))}


def _export_meta(export: dict) -> dict:
    return jsonable({k: v for k, v in export.items() if k in ("object", "type", "pathcode", "sha256")})


def latest_review(store, art_id: str) -> dict | None:
    """The developer's latest answer on the artifact's review cards (pending if none is answered)."""
    cards = store.artifact_cards(art_id, "review")
    answered = [c for c in cards if c["status"] not in ("pending", "expired")]
    card = answered[-1] if answered else (cards[-1] if cards else None)
    if not card:
        return None
    return {"card_id": card["id"], "status": card["status"], "note": card.get("note") or ""}
