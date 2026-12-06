"""Workflow tools: confirm the scope with the developer, ask the developer to do a step, install an artifact."""
from __future__ import annotations

import re
import time

from .base import StudioTool, ToolContext, ToolFailure, b64encode, obj
from .review import ORCH_KIND, is_version_kind, jsonable, latest_review

SCOPE_WAIT = 30 * 60
ACTION_WAIT = 2 * 60 * 60
NAME_RE = re.compile(r"[A-Za-z0-9_ *?|]{1,40}")
PROJECT_RE = re.compile(r"[A-Za-z0-9_ ]{1,40}")
MAX_INSTALL_BYTES = 20 * 1024 * 1024        # base64 of it must fit in one link message

INSTALL_TOOLS = {"par": "jde_omw_restore_par", "version": "jde_omw_version_specs", "orch": "jde_orch_import"}


# -- scope ---------------------------------------------------------------------------------------------------------
def confirm_scope(ctx: ToolContext, args: dict):
    projects = [p.strip().upper() for p in args["projects"] if p.strip()]
    names = [n.strip().upper() for n in args["names"] if n.strip()]
    for p in projects:
        if not PROJECT_RE.fullmatch(p):
            raise ToolFailure(f"project {p!r} has characters that are not allowed")
    for n in names:
        if not NAME_RE.fullmatch(n):
            raise ToolFailure(f"object name {n!r} has characters that are not allowed")
    if not projects or not names:
        raise ToolFailure("name at least one OMW project and one object name (or pattern such as R55DEMO*)")
    note = str(args.get("note") or "")[:500]
    card = ctx.ask("scope", {"projects": projects, "names": names, "note": note}, timeout=SCOPE_WAIT)
    if card["status"] == "expired":
        raise ToolFailure("the developer did not answer the scope card; nothing was changed")
    if card["status"] != "confirmed":
        raise ToolFailure("the developer declined this scope" + (f": {card['note']}" if card.get("note") else "") +
                          ". Agree the project and names with the developer, then ask again.")
    full_note = note + (f" | developer: {card['note']}" if card.get("note") else "")
    result = ctx.runner("jde_scope_set", {"projects": projects, "names": names, "note": full_note[:200]})
    return {"confirmed": True, "scope": (result or {}).get("scope", result) if isinstance(result, dict) else result,
            "developer_note": card.get("note") or ""}


# -- developer action ----------------------------------------------------------------------------------------------
def developer_action(ctx: ToolContext, args: dict):
    payload = {"instructions": args["instructions"].strip()}
    if args.get("title"):
        payload["title"] = args["title"].strip()
    card = ctx.ask("action", payload, timeout=ACTION_WAIT)
    if card["status"] == "expired":
        raise ToolFailure("the developer has not answered; ask again when they are ready")
    return {"status": card["status"], "note": card.get("note") or "",
            "next": "verify the result with the read or run tools" if card["status"] == "done" else
                    "read the developer's note, find the cause (e.g. jde_logs) and fix it before asking again"}


# -- install -------------------------------------------------------------------------------------------------------
def install_route(art: dict) -> str:
    if art["kind"] == ORCH_KIND:
        return "orch"
    if is_version_kind(art["kind"]):
        return "version"
    return "par"


def _split_version(art: dict) -> tuple[str, str]:
    obj_name, _, version = art["object"].partition("|")
    version = version or str((art.get("definition") or {}).get("version") or "")
    if not version:
        raise ToolFailure(f"artifact {art['id']} does not name its version (expected OBJECT|VERSION)")
    return obj_name, version


def _precheck(ctx: ToolContext, args: dict) -> tuple[dict, str, str]:
    """The artifact, its install route and the project; ToolFailure when it must not be installed."""
    art = ctx.artifact(args.get("artifact_id"))
    if (art["validation"] or {}).get("ok") is False:
        raise ToolFailure(f"{art['object']} failed validation; fix the definition, build and review it again")
    review = latest_review(ctx.store, art["id"])
    if review and review["status"] == "rejected":
        raise ToolFailure(f"the developer asked for changes to {art['object']}"
                          + (f": {review['note']}" if review.get("note") else "") + "; build it again")
    if art["size"] > MAX_INSTALL_BYTES:
        raise ToolFailure(f"{art['object']} is {art['size']} bytes; the link carries at most {MAX_INSTALL_BYTES}")
    route = install_route(art)
    project = str(args.get("project") or "").strip().upper()
    if route != "orch" and not project:
        raise ToolFailure("project is required: the OMW project of the confirmed scope")
    if route == "version":
        _split_version(art)
    if INSTALL_TOOLS[route] not in ctx.runner_tools:
        raise ToolFailure(f"the runner does not offer {INSTALL_TOOLS[route]} (its policy may be read-only)")
    return art, route, project


def install_approval_info(ctx: ToolContext, args: dict) -> dict:
    """What the approval card shows for jde_install (the install refuses if the artifact changed since).
    Raises ToolFailure, before any card, when the install would be refused."""
    art, route, project = _precheck(ctx, args)
    return {"artifact": {"id": art["id"], "object": art["object"], "kind": art["kind"], "omw_type": art["omw_type"],
                         "sha256": art["sha256"], "size": art["size"], "needs_build": art["needs_build"],
                         "validation_ok": (art["validation"] or {}).get("ok"),
                         "files": [f["name"] for f in art["files"]], "project": project or None,
                         "route": INSTALL_TOOLS[route]}}


def _next_step(art: dict, runner_tools=frozenset()) -> str:
    kind, name = art["kind"], art["object"].split("|")[0]
    if art["needs_build"]:
        if "jde_compile" in runner_tools:
            return (f"{name} must be compiled: build it with jde_compile, then verify it with jde_bsfn_call. If "
                    "jde_compile fails because the library is in use, or keeps failing, ask the developer with "
                    "jde_ask_developer to build it in BusBuild")
        return (f"{name} must be compiled: ask the developer with jde_ask_developer to build it in BusBuild "
                "and confirm, then verify it with jde_bsfn_call")
    if kind == ORCH_KIND:
        return "test it with jde_orch_run; move it into the UDO project with jde_omw_udo_move when it works"
    if kind.startswith("appl"):
        if "jde_app_run" in runner_tools:
            return "test the application with jde_app_run (it runs with the local specs, before check-in)"
        return ("ask the developer with jde_ask_developer to test the application in the client with the steps and "
                "expected results you give; jde_ais_form reaches it only after it is deployed to the server")
    if kind.startswith("ube"):
        return "run it with jde_ube_launch and read the output"
    if kind == "table":
        return (f"ask the developer with jde_ask_developer to generate {name} in the database before rows are "
                "written")
    return "check it with jde_object / jde_project and tell the developer what was installed"


def install(ctx: ToolContext, args: dict):
    art, route, project = _precheck(ctx, args)
    approved = ((ctx.approval or {}).get("payload") or {}).get("artifact") or {}
    if approved and approved.get("sha256") != art["sha256"]:
        raise ToolFailure("the artifact differs from the one the developer approved; ask again")
    data = ctx.artifact_bytes(art)
    if route == "par":
        files = ctx.store.artifact_files(art["id"])
        call = {"project": project, "object": art["object"], "type": art["omw_type"], "par_b64": b64encode(data),
                "sha256": art["sha256"]}
        if files:
            call["files_b64"] = {name: b64encode(blob) for name, blob in files.items()}
    elif route == "version":
        obj_name, version = _split_version(art)
        call = {"project": project, "object": obj_name, "version": version, "specs_b64": b64encode(data),
                "sha256": art["sha256"]}
    else:
        call = {"zip_b64": b64encode(data), "sha256": art["sha256"]}
    tool = INSTALL_TOOLS[route]
    result = ctx.runner(tool, call, timeout=900)
    record = {"project": project or None, "tool": tool, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "result": jsonable(result)}
    ctx.store.update_artifact(art["id"], status="installed", install=record)
    for card in ctx.store.artifact_cards(art["id"], "review"):
        if card["status"] == "pending":
            ctx.store.answer_card(card["id"], "accept", "accepted with the install approval")
    return {"installed": True, "artifact_id": art["id"], "object": art["object"], "project": project or None,
            "tool": tool, "runner_result": result, "needs_build": art["needs_build"],
            "next": _next_step(art, ctx.runner_tools)}


NAMES = {"type": "array", "maxItems": 200, "items": {"type": "string", "maxLength": 40}}

TOOLS = [
    StudioTool("jde_confirm_scope", "Ask the developer to confirm the scope of a change: the OMW project(s) and the "
                                    "object names (patterns allowed, e.g. R55DEMO*). The developer sees a card and "
                                    "confirms or declines; on confirmation the runner records the scope. Every "
                                    "install and change is checked against it.",
               obj(["projects", "names"],
                   projects={"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 40},
                             "description": "OMW projects, e.g. PRJ100_01"},
                   names=NAMES,
                   note={"type": "string", "maxLength": 500, "description": "What will be changed and why"}),
               confirm_scope, requires=("jde_scope_set",)),
    StudioTool("jde_ask_developer", "Ask the developer to do a step the Studio cannot do (e.g. 'build B55DEMO1 "
                                       "in BusBuild, then confirm', generate a table, check a form). Waits until the "
                                       "developer answers Done or Failed, with an optional note.",
               obj(["instructions"],
                   instructions={"type": "string", "maxLength": 4000,
                                 "description": "Exact steps, with object names and where to click"},
                   title={"type": "string", "maxLength": 120, "description": "Short title for the card"}),
               developer_action),
    StudioTool("jde_install", "Install a reviewed artifact through the runner: a PAR into the OMW project "
                              "(jde_omw_restore_par), version specs into a version (jde_omw_version_specs), or an "
                              "orchestration into the DV Orchestrator Studio (jde_orch_import). Needs a confirmed "
                              "scope and the developer's approval. Never checks in or promotes.",
               obj(["artifact_id"],
                   artifact_id={"type": "string", "maxLength": 20, "pattern": r"art_[0-9a-f]{12}"},
                   project={"type": "string", "maxLength": 40,
                            "description": "OMW project (required except for orchestrations)"}),
               install, writes=True, requires=("jde_omw_restore_par|jde_omw_version_specs|jde_orch_import",),
               approval_info=install_approval_info),
]
