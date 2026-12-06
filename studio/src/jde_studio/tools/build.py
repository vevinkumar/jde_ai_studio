"""Build tools: generate objects and orchestrations with jdekit, keep them as artifacts, show them for review."""
from __future__ import annotations

from .. import kit
from .base import StudioTool, ToolContext, ToolFailure, obj
from .review import (ORCH_KIND, compare_with_current, describe, fit, is_version_kind, jsonable, latest_review,
                     validate)

ORCH_DESCRIPTION = "orchestration (AI/MCP tool) as an Orchestrator Studio import zip"


def _orch_available() -> bool:
    try:
        kit.orch()
        return True
    except kit.KitUnavailable:
        return False


def build_kinds(ctx: ToolContext, args: dict):
    try:
        kinds = dict(kit.api().kinds())
    except kit.KitUnavailable as e:
        raise ToolFailure(str(e)) from None
    if _orch_available():
        kinds[ORCH_KIND] = ORCH_DESCRIPTION + " (build it with jde_orch_build)"
    return {"kinds": kinds, "hint": "call jde_build_help(kind) for the definition format before jde_build"}


def build_help(ctx: ToolContext, args: dict):
    kind = args["kind"].strip()
    try:
        if kind == ORCH_KIND:
            text = kit.orch().definition_help()
        else:
            text = kit.api().definition_help(kind)
    except kit.KitUnavailable as e:
        raise ToolFailure(str(e)) from None
    except Exception as e:  # noqa: BLE001  (BuildError: unknown kind)
        raise ToolFailure(str(e)) from None
    return {"kind": kind, "definition_help": text}


def _summary_card(ctx: ToolContext, art_id: str, art: dict, validation: dict) -> str:
    """Show a review card for the artifact; earlier unanswered review cards of the same object expire."""
    for card in ctx.store.cards(ctx.conversation_id):
        if card["kind"] == "review" and card["status"] == "pending" and \
                card["payload"].get("object") == art["object"]:
            ctx.store.expire_card(card["id"])
    payload = {"artifact_id": art_id, "object": art["object"], "kind": art["kind"], "omw_type": art["omw_type"],
               "sha256": art["sha256"], "summary": art["summary"][:40], "needs_build": art["needs_build"],
               "validation": {"ok": validation.get("ok"), "errors": len(validation.get("errors", [])),
                              "warnings": len(validation.get("warnings", []))}}
    return ctx.show("review", payload, artifact_id=art_id)


def _store(ctx: ToolContext, kind: str, obj_name: str, omw_type: str, data: bytes, files: dict, summary: list,
           warnings: list, needs_build: bool, definition: dict) -> dict:
    """Validate, describe and compare a generated file, keep it as an artifact and show a review card."""
    validation = validate(kind, data, ctx.specs)
    art_id = ctx.store.add_artifact(ctx.conversation_id, ctx.runner_id, kind, obj_name, omw_type, data, files=files,
                                    summary=jsonable(summary), warnings=jsonable(warnings), validation=validation,
                                    needs_build=needs_build, definition=definition)
    art = ctx.store.artifact(art_id)
    review = {"describe": describe(kind, data), **compare_with_current(ctx, art, data)}
    ctx.store.update_artifact(art_id, review=review)
    card_id = _summary_card(ctx, art_id, art, validation)
    diff = review.get("diff") or ""
    out = {"artifact_id": art_id, "kind": kind, "object": obj_name, "omw_type": omw_type, "sha256": art["sha256"],
           "size": len(data), "files": [f["name"] for f in art["files"]], "summary": art["summary"],
           "warnings": art["warnings"], "validation": validation, "needs_build": needs_build,
           "compared_with_current": bool(review.get("current")),
           "diff_lines": len(diff.splitlines()), "review_card": card_id}
    if review.get("note"):
        out["compare_note"] = review["note"]
    if validation.get("ok") is False:
        out["next"] = "validation failed: fix the definition and build again; it cannot be installed like this"
    else:
        out["next"] = ("the developer sees a review card; read the event rules and the diff with jde_review, "
                       "then install with jde_install")
    return fit(out)


def build(ctx: ToolContext, args: dict):
    kind, definition = args["kind"].strip(), args["definition"]
    if kind == ORCH_KIND:
        return orch_build(ctx, {"definition": definition})
    try:
        api = kit.api()
        from jdekit.specs import SpecError
    except (kit.KitUnavailable, ImportError) as e:
        raise ToolFailure(str(e)) from None
    try:
        result = api.build(kind, definition, ctx.specs)
    except api.BuildError as e:
        raise ToolFailure(f"cannot build {kind}: {e}") from None
    except SpecError as e:
        raise ToolFailure(f"cannot build {kind}: a layout it needs is missing: {e}") from None
    except Exception as e:  # noqa: BLE001  (a generator fault is reported, the turn goes on)
        raise ToolFailure(f"the {kind} generator failed: {type(e).__name__}: {e}") from None
    if not isinstance(result.par, (bytes, bytearray)) or not result.par:
        raise ToolFailure(f"the {kind} generator returned no file")
    files = {str(k): bytes(v if isinstance(v, (bytes, bytearray)) else str(v).encode("utf-8"))
             for k, v in (result.files or {}).items()}
    return _store(ctx, kind, result.object, result.omw_type, bytes(result.par), files, list(result.summary or []),
                  list(result.warnings or []), bool(result.needs_build), definition)


def orch_build(ctx: ToolContext, args: dict):
    definition = args["definition"]
    try:
        orch = kit.orch()
    except kit.KitUnavailable as e:
        raise ToolFailure(str(e)) from None
    try:
        data = orch.build(definition)
    except Exception as e:  # noqa: BLE001  (definition errors carry their message)
        raise ToolFailure(f"cannot build the orchestration: {e}") from None
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ToolFailure("the orchestration builder returned no file")
    info = describe(ORCH_KIND, bytes(data))
    name = str(definition.get("name") or info.get("name") or "orchestration")[:60]
    summary = info.get("summary") if isinstance(info.get("summary"), list) else \
        [f"orchestration {name}"] + [f"{k}: {v}" for k, v in info.items() if isinstance(v, (str, int))][:20]
    return _store(ctx, ORCH_KIND, name, "UDO", bytes(data), {}, summary, [], False, definition)


def review_artifact(ctx: ToolContext, args: dict):
    art = ctx.artifact(args["artifact_id"])
    data = ctx.artifact_bytes(art)
    review = {"describe": describe(art["kind"], data), **compare_with_current(ctx, art, data)}
    ctx.store.update_artifact(art["id"], review=review)
    out = {"artifact_id": art["id"], "kind": art["kind"], "object": art["object"], "omw_type": art["omw_type"],
           "sha256": art["sha256"], "status": art["status"], "summary": art["summary"], "warnings": art["warnings"],
           "validation": art["validation"], "needs_build": art["needs_build"],
           "developer_review": latest_review(ctx.store, art["id"]), **review}
    if is_version_kind(art["kind"]):
        out["note"] = "a version specs zip: data selection, sequencing and processing option values"
    return fit(out)


KIND = {"type": "string", "maxLength": 40, "description": "A kind from jde_build_kinds, e.g. table, ube_patch"}
ART = {"type": "string", "maxLength": 20, "pattern": r"art_[0-9a-f]{12}", "description": "artifact_id from jde_build"}

TOOLS = [
    StudioTool("jde_build_kinds", "What jde_build can generate: kinds of objects and a one-line description of "
                                  "each definition.", obj(), build_kinds),
    StudioTool("jde_build_help", "The definition format of one kind (fields, event rule wording, examples). Read "
                                 "it before writing a definition.", obj(["kind"], kind=KIND), build_help),
    StudioTool("jde_build", "Generate a new or changed object from a definition (a PAR, or a version specs zip). "
                            "The Studio validates it, compares it with the current object, keeps it as an artifact "
                            "and shows the developer a review card. Nothing is written to JDE: install it with "
                            "jde_install.",
               obj(["kind", "definition"], kind=KIND,
                   definition={"type": "object", "description": "The definition in the format of jde_build_help"}),
               build),
    StudioTool("jde_orch_build", "Generate an orchestration (Orchestrator Studio import zip) from a definition "
                                 "(format: jde_build_help kind 'orch'). Kept as an artifact with a lint report and a "
                                 "review card; install with jde_install.",
               obj(["definition"], definition={"type": "object"}), orch_build),
    StudioTool("jde_review", "Review an artifact: summary, event rules as text, validation report, the developer's "
                             "review answer, and the diff against the object as it is now.",
               obj(["artifact_id"], artifact_id=ART), review_artifact),
]
