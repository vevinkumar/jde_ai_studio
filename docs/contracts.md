# Contracts between the packages

This file is the shared interface for the four packages. Change it only together with every package that uses
the part you change.

```
jde_ai_studio/
  runner/   jde_runner   runs on the developer's fat client; kernel, OMW, AIS calls        (Windows, stdlib)
  jdekit/   jdekit       pure Python: PARs, spec layouts, event rules, generators, checks (any OS, stdlib)
  studio/   jde_studio   portal and agent; runs generators, asks the developer, drives runners (any OS, stdlib)
  profiles/              example instance profile and policy
  docs/                  architecture, configuration, contracts, provenance notes per package
```

## 1. Runner tools

Every tool is a `ToolSpec` in a feature module under `runner/src/jde_runner/features/` (see
`features/__init__.py`). The handler runs in a worker process: `handler(ctx, args) -> JSON-serialisable result`.
`ctx` (`context.py`) gives `profile`, `policy`, `backend` (lazily attached session), `reader`, `meta`,
`work_dir`, and `error(message)`.

* `access="write"` tools are listed only when the policy mode is `build`. Before the handler runs, the policy's
  `refused_actions` are checked against `ToolSpec.action`. Inside the handler, call the guard
  (`guard.py`): `require_write_env(ctx)` always, plus `require_project`, `require_name`, `require_custom_table`
  as they apply. Never check in, promote, change a project status, delete an object or transfer.
* `audience="studio"` tools are offered only over the Studio link, never to agents over stdio MCP. Use it for
  bulk or binary results (base64) that a model should not read.
* Binary content travels as base64 in JSON with a `sha256` (hex, of the decoded bytes). A receiving side checks the
  hash before using the bytes.
* Per-feature settings come from the profile: `ctx.profile.section("ais")`, `section("omw")`, `section("ube")`.
* `kernel.jdb.JdbBackend` exposes `fn(name, restype, argtypes, required=True)`, `henv`, `huser` and `system_bin`
  for feature modules that need more kernel functions. The fake backend raises `KernelError` for them; write
  logic so that it can be tested with your own fakes.

### Tool list

`M` = offered to agents, `S` = Studio only. `R`/`W` = read/write; for write tools the action name is in brackets.

| Package | Tool | Aud | Acc | Arguments | Result |
|---|---|---|---|---|---|
| core (done) | `jde_probe`, `jde_table_columns`, `jde_count`, `jde_query`, `jde_dd_item`, `jde_udc`, `jde_find_objects`, `jde_object`, `jde_project`, `jde_where_used`, `jde_scope_show` | M | R | see `features/core.py` | |
| core (done) | `jde_scope_set` | S | W (scope) | `projects`, `names`, `note` | `{"scope"}` |
| dev_read | `jde_bsfn_info` | M | R | `function` | `{"function", "object", "description", "ds_template", "parameters": [{"name", "alias", "type", "length", "decimals", "required"}]}` |
| dev_read | `jde_spec_export` | S | R | `object`, `type`?, `pathcode`? (default: the session's path code) | `{"object", "type", "pathcode", "par_b64", "sha256", "files": [...]}`; spec XML from the central objects spec tables, in PAR layout |
| dev_read | `jde_central_get` | S | R | `object`, `type`?, `pathcode`? | `{"object", "pathcode", "par_b64", "sha256", "files"}`; the checked-in PAR from the OMW repository (includes C source for BSFNs) |
| dev_read | `jde_versions` | M | R | `object`, `versions`?, `po`?, `data_selection`? | versions with processing option values and data selection |
| dev_read | `jde_logs` | M | R | `action` (`settings`, `files`, `show`), `file`?, `grep`?, `since`? | runtime log settings, files, lines |
| run | `jde_bsfn_call` | M | W (bsfn_call) | `function`, `inputs` {member: value} | `{"function", "return_code", "outputs": {...}, "errors": [...]}` |
| run | `jde_ube_launch` | M | W (ube_launch) | `report`, `version`, `wait_seconds`? | `{"report", "version", "job", "status", "outputs": [...]}` |
| run | `jde_ube_jobs` | M | R | `report`?, `version`?, `max_rows`? | recent jobs and their status |
| run | `jde_ube_output` | S | R | `job` or `file` | `{"file", "data_b64", "sha256"}` |
| omw | `jde_omw_projects` | M | R | `prefix` | projects, objects, next free names by the naming convention |
| omw | `jde_omw_project_create` | M | W (project_create) | `project`, `description` | |
| omw | `jde_omw_add_object` | M | W (add_object) | `project`, `object`, `type` | |
| omw | `jde_omw_restore_par` | S | W (restore) | `project`, `object`, `type`, `par_b64`, `sha256`, `files_b64`? {name: b64} | install a PAR into the project (new or existing object), source files for BSFNs; verifies the load |
| omw | `jde_omw_save` | M | W (save) | `project`, `object`, `type` | |
| omw | `jde_omw_copy` | M | W (copy) | `project`, `source`, `target`, `type`, `description` | |
| omw | `jde_omw_version_create` | M | W (version_create) | `project`, `object`, `version`, `from_version`, `description` | |
| omw | `jde_omw_version_specs` | S | W (version_specs) | `project`, `object`, `version`, `specs_b64`, `sha256` | data selection, sequencing and PO values of a version |
| omw | `jde_omw_udo_move` | M | W (udo_move) | `project`, `names`, `dry_run`? | moves UDOs into the project |
| omw | `jde_omw_generate_table` | M | W (generate_table) | `project`, `table` | generates a table in the environment's data source |
| ddudc | `jde_dd_create`, `jde_udc_create` | M | W (dd_create / udc_create) | `project`, `definition` | |
| rows | `jde_rows_write` | M | W (rows) | `table`, `op` (insert/update/delete), `values`, `key` | test rows, custom tables only |
| tasks | `jde_task_tree` | M | R | `view`?, `task`? | |
| tasks | `jde_task_create` | M | W (task_create) | `project`, `definition` | menus and tasks |
| ais | `jde_ais_check` | M | R | | AIS reachable, signed on |
| ais | `jde_ais_form` | M | W (form_request) | `form` (e.g. P01012_W01012B), `version`?, `actions` [...], `return_controls`?, `max_rows`? | AIS form service request: runs a form on the DV AIS server |
| ais | `jde_orch_import` | S | W (orch_import) | `zip_b64`, `sha256` | imports orchestration UDOs into the DV Orchestrator Studio |
| ais | `jde_orch_run` | M | W (orch_run) | `name`, `inputs` | test run of an orchestration |
| app | `jde_app_run` | M | W (app_run) | `application`, `form`, `version`?, `steps` [...], `expect`? | runs a form headless on the client's local web client with local specs; `opened`, `steps`, `final`, `problems`, `passed`. Needs extended feature `app_run` |
| compile | `jde_compile` | M | W (compile) | `members` [B55..., N55..., F55...], `compile`? | C generation (NER, TER), compile, BusBuild link; `ok`, `compiled`, `link` {`status`, `relinked`, `output`, `backup`}. Needs extended feature `busbuild` |

Optional arguments beyond the table: `jde_spec_export` `versions`; `jde_versions` `pathcode`; `jde_ube_jobs`
`days`; `jde_ube_output` `kind`; `jde_logs` filters; `jde_omw_version_create` `no_po`, `po_template`;
`jde_rows_write` `index`; `jde_task_tree` `depth`; `jde_ais_form` `find_on_entry`, `form_inputs`,
`service_action`; `jde_orch_import` `overwrite`, `dry_run`; `jde_orch_run` `expect`, `status`. Each package doc
has the details.

Profile sections: `ais` {`url`, `user`, `environment`, `role`, `timeout_seconds`}; `omw` {`save_pathcode`,
`save_datasource`, `release`}; `ube` {`batch_datasource`, `print_queue`}; `app_run` {`proxy`, `timeout_seconds`};
`compile` {`vcvars`, `cflags`, `timeout_seconds`, `read_timeout_seconds`}. Policy: `extended_features`
(`app_run`, `busbuild`); tools of a feature that is not switched on are not listed. The AIS password is stored in Windows
Credential Manager by the runner command `python -m jde_runner ais-login` and never written to a file.

## 2. jdekit

`jdekit/src/jdekit/api.py` is the entry point: `build`, `describe`, `diff`, `validate`, `layouts_from_export`,
`kinds`, `definition_help`. `specs.py` defines the `SpecProvider` shapes. Generators register their kinds with
`api.register` and are listed in `builders/__init__.py`. Version kinds (`ube_version`, `appl_version`) produce a version specs zip: RDASPEC data selection and
sequencing records (UBE versions), plus `PODATA/<OBJECT>.<VERSION>.json` with the processing option template and
values (format in `docs/jdekit-appl.md`). The runner's `jde_omw_version_specs` installs both parts.
Orchestrations: `jdekit.orch` with
`build(definition) -> bytes` (Orchestrator Studio import zip), `lint(zip) -> dict`, `inspect(zip) -> dict`.

## 3. Studio

Tools that run in the Studio (generators, review, scope, developer actions) live in
`studio/src/jde_studio/tools/`. The agent offers the model the runner's `audience: model` tools plus the Studio
tools. Approval: any runner tool with `readOnlyHint: false`, and any Studio tool marked as writing, needs an
approval card. Cards: approval, scope confirmation, developer action (e.g. "build B55DEMO1 in BusBuild, then
confirm"), artifact review. Card API: `POST /api/cards/<id>` with `{"answer", "note"}`; see
`docs/studio-dev.md`. Studio tools: `jde_build_kinds`, `jde_build_help`, `jde_build`, `jde_orch_build`,
`jde_review`, `jde_view_spec`, `jde_compare`, `jde_confirm_scope`, `jde_ask_developer`, `jde_install`.

## 4. Rules for every package

* Standard library only, Python 3.10+.
* Generic product code: no customer, site, server, user or project names. Example objects use system code 55
  with neutral names (F55DEMO1, R55DEMO1, PRJ100_01).
* Comments describe what the code does, never how a format or function was found.
* Every external function, structure, table or file format you rely on gets a row in
  `docs/provenance/<package>.md` (source: Oracle documentation, shipped client headers, or the customer's own
  data and exports). `PTI.dll` (OMW automation) is a client export; record it as such.
* Tests run offline on any OS: `python -m unittest discover -s tests -t .` in the package folder.
