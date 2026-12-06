# Studio: development tools, cards and artifacts

The Studio's side of development. The agent works with two kinds of tools:

* **Runner tools** whose `annotations.audience` is `model` (listed by the runner in its hello). Runner tools with
  audience `studio` (`jde_spec_export`, `jde_scope_set`, `jde_omw_restore_par`, `jde_omw_version_specs`,
  `jde_orch_import`, ...) are never offered to the model; only Studio tools call them.
* **Studio tools** (`studio/src/jde_studio/tools/`): they run in the Studio and call runner tools themselves.
  A Studio tool is offered only when the runner lists the runner tools it needs (e.g. `jde_install` only when
  the runner offers an install tool, which it does in build mode).

Results of runner tools are MCP results whose text is JSON. When a runner tool answers with a running job, the
Studio tool waits for it with `jde_job_status` (up to 30 minutes).

## Studio tools

| Tool | Arguments | Result | Card |
|---|---|---|---|
| `jde_build_kinds` | | `{"kinds": {kind: description}}` (jdekit kinds, plus `orch` when `jdekit.orch` is available) | |
| `jde_build_help` | `kind` | `{"kind", "definition_help"}` | |
| `jde_build` | `kind`, `definition` | `{"artifact_id", "object", "omw_type", "sha256", "summary", "warnings", "validation", "needs_build", "compared_with_current", "diff_lines", "review_card", "next"}` | review |
| `jde_orch_build` | `definition` | as `jde_build`, kind `orch` (lint report as validation) | review |
| `jde_review` | `artifact_id` | summary, `describe` (event rules as text), validation, `diff` against the current object, `developer_review` | |
| `jde_view_spec` | `object`, `type`?, `pathcode`?, `find`? | the object's current specs described by jdekit; `find` keeps only matching lines with context | |
| `jde_compare` | `object`, `from_pathcode`, `to_pathcode`, `type`?, `find`? | `{"identical", "diff", "from", "to"}` | |
| `jde_confirm_scope` | `projects` (1-4), `names` (patterns allowed), `note`? | `{"confirmed", "scope", "developer_note"}`; on confirmation calls runner `jde_scope_set` | scope |
| `jde_ask_developer` | `instructions`, `title`? | `{"status": "done" or "failed", "note"}`; waits up to 2 hours | action |
| `jde_install` | `artifact_id`, `project` (not for orchestrations) | `{"installed", "tool", "runner_result", "needs_build", "next"}` | approval |

`jde_install` routes by the artifact's kind:

| Artifact | Runner tool | Arguments sent |
|---|---|---|
| PAR (table, view, dstr, gt, bsfn, ner, ter, ube, appl and their patch/clone kinds) | `jde_omw_restore_par` | `project`, `object`, `type` (OMW type), `par_b64`, `sha256`, `files_b64` (e.g. C source and header) |
| `*_version` kinds (object `R55DEMO1\|VER0001`) | `jde_omw_version_specs` | `project`, `object`, `version`, `specs_b64`, `sha256` |
| `orch` | `jde_orch_import` | `zip_b64`, `sha256` |

It refuses, before any card, an artifact that failed validation, one the developer asked to change, one larger
than 20 MB, or an install without a project. The approval card carries the artifact's SHA-256 and the install
checks it again. After the install, pending review cards of the artifact count as accepted. `needs_build`
(C business functions, NER, TER) means the object must be compiled: with `jde_compile` when the runner offers it,
otherwise the result says to ask the developer with `jde_ask_developer` to build it in BusBuild. Verify with
`jde_bsfn_call`. Applications are tested with `jde_app_run` when the runner offers it (local specs, before
check-in); otherwise the developer tests them, since `jde_ais_form` reaches only deployed applications.

Long results (event rules of big objects, long diffs) are cut to about 50,000 characters and say so; use `find`.

## Cards

| Kind | Raised by | Answers | Holds the turn |
|---|---|---|---|
| approval | runner tools with `readOnlyHint: false`, Studio tools with `writes=True` (`jde_install`); every tool with `approval: all` | approve / decline | yes (30 minutes) |
| scope | `jde_confirm_scope` | confirm / decline, with a note | yes (30 minutes) |
| action | `jde_ask_developer` | done / failed, with a note | yes (2 hours) |
| review | `jde_build`, `jde_orch_build` | accept ("Looks good") / reject ("Request changes"), with a note | no |

A card that is not answered in time expires; a Studio restart expires every pending card that holds a turn.
Rebuilding the same object expires its earlier unanswered review card. A review answered with "Request changes"
while the assistant is idle becomes a message to the assistant ("Review of R55DEMO1 (art_...): changes
requested" and the note).

HTTP API (bearer token as for the rest of the API):

* `GET /api/conversations/<id>`: `conversation`, `messages`, `cards`, `artifacts` (without content), and
  `approvals` (approval cards in the earlier shape).
* `POST /api/cards/<card id>` `{"answer": "approve"|"decline"|"confirm"|"done"|"failed"|"accept"|"reject",
  "note": "..."}`; 400 for an answer that does not fit the card, 409 when already answered.
* `POST /api/approvals/<apr id>` `{"approve": true|false}` (kept for earlier clients).
* `GET /api/artifacts/<id>`: metadata, validation, review (describe, diff, current export), cards, file name.
* `GET /api/artifacts/<id>/download[?file=<name>]`: the artifact (header `X-Content-SHA256`) or one extra file.

## Artifacts

Stored in the Studio database (`artifacts`, `artifact_files`): kind, object, OMW type, SHA-256, size, content,
extra files, summary, warnings, validation report, review (jdekit description, diff, the current export it was
compared with), the definition, status (`built`, `installed`) and the install record. An artifact can be used
by any conversation with the same runner.

## Spec provider

`RunnerSpecProvider` implements jdekit's `SpecProvider` for the generators and the validator:
`table`, `view`, `ds` through runner `jde_spec_export` (content checked against its SHA-256, turned into layouts
by `jdekit.api.layouts_from_export`), `dd` through runner `jde_dd_item` (data type, size, decimals, C name,
description). Exports and items are cached per conversation (up to 64 exports, 50 conversations). Missing
layouts raise `jdekit.specs.SpecError`, which `jde_build` reports as a tool error.

## jdekit

The Studio imports jdekit lazily (`jde_studio/kit.py`). When it is not installed it looks in `JDEKIT_PATH`, then
in `jdekit/src` of the repository. `PYTHONPATH` pointing at `jdekit/src` works too. Without jdekit the build and
review tools answer with an explanation; the rest of the Studio works.

## Limits

* Compiling (`jde_compile`) and headless application runs (`jde_app_run`) are extended features and
  are offered only when the runner's policy switches them on; otherwise the developer builds in BusBuild and tests
  applications in the client.
* Nothing is checked in, promoted, transferred or deleted; the runner's policy refuses these as well.
* An artifact travels in one signed link message: at most 20 MB.
* Card answers are not tied to a user identity yet (pilot: one access token per Studio).
