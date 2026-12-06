# Runner: build tools (OMW, data dictionary, UDCs, test rows, menus)

Write tools that put new or changed objects into an OMW project on the developer's fat client, plus two read
tools. They run in the runner's worker process through the signed-in E1 session: the JDB API, the spec API and
`PTI.dll` (OMW automation). See [architecture](architecture.md) and [configuration](configuration.md).

**Nothing is ever checked in, promoted, transferred, deleted or status-changed.** Those steps stay with the
developer in the client. The OMW call layer (`kernel/omw.py`) refuses them whatever a caller asks, and allows only
the OMW calls listed under [Limits](#limits). Project-level PAR loads are refused too.

| Tool | Audience | Access (action) | Use |
|---|---|---|---|
| `jde_omw_projects` | agents | read | Projects of a base, their objects, the next free convention projects |
| `jde_omw_project_create` | agents | write (`project_create`) | New OMW project named by the convention |
| `jde_omw_add_object` | agents | write (`add_object`) | Add an existing object to a project |
| `jde_omw_restore_par` | Studio | write (`restore`) | Install an object PAR into the project and verify the load |
| `jde_omw_save` | agents | write (`save`) | OMW save of a project object |
| `jde_omw_copy` | agents | write (`copy`) | New object as a copy of an existing one |
| `jde_omw_version_create` | agents | write (`version_create`) | New batch or interactive version from an existing one |
| `jde_omw_version_specs` | Studio | write (`version_specs`) | Data selection, sequencing and header of a batch version |
| `jde_omw_generate_table` | agents | write (`generate_table`) | Create a new project table in the database |
| `jde_omw_udo_move` | agents | write (`udo_move`) | Move UDOs into the UDO project before Request Publish |
| `jde_dd_create` | agents | write (`dd_create`) | New data dictionary item |
| `jde_udc_create` | agents | write (`udc_create`) | New user defined code type with values |
| `jde_rows_write` | agents | write (`rows`) | Insert, update or delete test rows in custom tables |
| `jde_task_tree` | agents | read | Tasks of a task view (menus) |
| `jde_task_create` | agents | write (`task_create`) | New folders, application and report tasks |

`jde_omw_generate_table` is an addition to the contract tool list.

## Settings

Profile section `omw` (required by every OMW, DD, UDC and task write tool; the tools fail with a clear message
when it or one of its keys is missing):

| Key | Meaning |
|---|---|
| `save_pathcode` | Path code of the write environment's OMW save location (table F98230), e.g. the path code OMW Save writes to |
| `save_datasource` | Data source of that save location, e.g. `Central Objects - <save path code>` |
| `release` | Release of the objects, e.g. `E920` |
| `project_type`, `project_severity` | Optional: project type (UDC H92/PT) and severity (H92/SV) of new projects; default `02` and `11` |

```json
"omw": {"save_pathcode": "DEMOSAVE", "save_datasource": "Central Objects - DEMOSAVE", "release": "E920"}
```

The path code folder (`<install>\<path code>`, next to the client's `system` folder) holds the source and header
files the tools place and the table headers they read row layouts from (`include64\<table>.h`).

## Guards

Every write tool checks, inside the worker:

* the signed-in environment is in the policy's `write_environments`;
* the project matches the policy's `project_patterns` and is in the confirmed scope (`jde_scope_set`);
* every object, data item, UDC and task it creates or changes is a custom name (system codes of the policy,
  55-59) in the confirmed scope. UDCs are checked as `SY|RT` (or `SY/RT`) in the scope, with a custom system
  code; UDOs (which carry no system code) by their UDO or OMW name in the scope;
* row writes go only to custom tables `F55`-`F59`;
* the policy's `refused_actions` (checked before the tool runs).

### Project naming convention

The objects of one change are split over up to four projects by whether they need a package build:

| Project | Build | OMW object types |
|---|---|---|
| `<BASE>_<NN>` | build | `APPL`, `UBE`, `UBEVER`, `TBLE`, `BSFN`, `BSVW`, `DSTR`, `GT`, `DD` |
| `<BASE>_<NN>N` | no build | `APPLVER`, `UDC`, `RPDF`, `XMLP`, `SVCT` |
| `<BASE>_<NN>V` | no build | menus and tasks: `MENU`, `SE_*`, `ACT_*` |
| `<BASE>_<NN>U` | no build | UDOs: `ORCH`, `SREQ`, `RULE`, `XREF`, `WLST`, `SCHEDULE`, `QUERY`, `E1PAGE`, ... |

BASE is `[A-Z0-9_]`, NN two digits, at most 30 characters in all (e.g. `PRJ100_01`, `PRJ100_01N`). A follow-up
change of the same base uses the next sequence. `jde_omw_project_create` accepts only convention names; every tool
that places an object refuses a type that belongs to another kind of project and names the right one. Types the
convention does not list pass with a note.

## Tools

### `jde_omw_projects`

Arguments: `prefix` (the base, e.g. `PRJ100`). Result: `projects` (id, description, status, type, severity, the
parsed convention, objects with `misplaced` where the convention puts them elsewhere; at most 40 projects),
`next_convention_projects` (`sequence`, `projects` build/N/V/U), `next_free` (the next number of a numbered
series such as `PRJ1000`), `allowed_patterns`.

### `jde_omw_project_create`

Arguments: `project`, `description` (30 characters are kept). Refused when the project exists. Creates the
project row and adds the signed-in user as developer. Project system code: the policy's first custom system code.

### `jde_omw_add_object`, `jde_omw_save`

Arguments: `project`, `object`, `type` (`APPL`, `UBE`, `UBEVER`, `TBLE`, `BSFN`, `BSVW`, `DSTR`, `GT`, `DD`,
`APPLVER`, `UDC`, `RPDF`, `XMLP`, `SVCT`). Versions are named `OBJECT|VERSION`, UDCs `SY|RT`. Adding an object
that is already in the project changes nothing. `save` needs the object in the project; OMW refuses a second
save of the same object within one second (the tool keeps the gap).

### `jde_omw_copy`

Arguments: `project`, `source`, `target`, `type` (`UBE`, `APPL`, `TBLE`, `BSVW`, `DSTR`, `GT`), `description`
(at most 60). Creates the object librarian row, the project row and local specs as a copy. Versions are not
copied. The system code comes from the target name (`F56DEMO1` → 56). Then install the target's own PAR.

### `jde_omw_restore_par` (Studio)

Arguments: `project`, `object`, `type` (`UBE`, `APPL`, `DSTR`, `TBLE`, `BSVW`, `GT`, `BSFN`), `par_b64`, `sha256`,
`files_b64` (BSFN only: `{"source/B55DEMO1.c": base64, "include/B55DEMO1.h": base64}`, or a value
`{"b64", "sha256"}` to have it hash-checked; bare `B55DEMO1.c` / `.h` go to `source` / `include`; only the
object's own files).

The PAR's SHA-256 must match. It must be an object PAR of `object` (specs.zip, F9860.xml) of the given type.

* **Existing object** (must be in the project): the PAR of its last save is backed up (`previous_save`), the
  current local object is saved and that PAR backed up (`before_restore`), description / column prefix /
  processing option template are taken from the PAR. Then the PAR's records replace the object's records in the
  save location's spec tables (event rules first; the object's old event rules are removed too). The number of
  records written per spec type must equal the PAR's, else the tool stops before the local specs are touched
  (run `jde_omw_save` to reset the save location). Then OMW restores the object from the save location into the
  local specs and saves it again. Tables and business views also get their `include`/`include64` headers placed
  in the path code, so C code that uses them compiles.
* **Business functions (C or NER)**: the PAR is imported by OMW; a new one first gets its object librarian rows
  (F9860, F9862 per function, the F9861 checkout row of this machine) and is added to the project. The source and
  header files of the PAR and `files_b64` are placed in the path code (`source`, `include`, `source64`,
  `include64`; an existing 64-bit file is only replaced when its 32-bit file changed, because the OMW save
  regenerates it). Then OMW saves the object.
* **New objects of other types**: create them first with `jde_omw_copy`.
* **Load check**: the PAR of the follow-up save must have the input PAR's spec files and record counts per spec
  type (an event rule file counts one record per line). The result field `loaded` gives
  `{type: {par: [files, records], loaded: [files, records]}}`; a difference fails the call and names the
  `before_restore` backup to install again.

Backups go to the runner's work folder, `files/omw_backup/<OBJECT>_<time>_<tag>.<ext>` (changed source and header
files as `.txt`). Result: `created`, `loaded`, `verified`, `backups`, `files`, `staged`, and `needs_build` when the
developer must compile in the client: a C business function, an NER, or a table with table event rules. Build it
with `jde_compile` (when the policy switches on `busbuild`, see [runner-app-compile.md](runner-app-compile.md)) or
in the client with BusBuild before testing it.

### `jde_omw_version_create`

Arguments: `project`, `object`, `version` (1-10 characters; `XJDE*` / `ZJDE*` are refused), `from_version`
(`VERSION` of the same object or `OBJECT|VERSION`), `description` (at most 50), optional `no_po` (clear the
processing option template and values) and `po_template` (set a template, values blank). Copies the version row
and, for a batch version, its local version spec records, then adds `OBJECT|VERSION` as `UBEVER` or `APPLVER`
(interactive versions belong in the `N` project).

### `jde_omw_version_specs` (Studio)

Arguments: `project`, `object`, `version`, `specs_b64`, `sha256`. The zip (built by jdekit's `ube_version` /
`appl_version`) holds, for that version only:

* `RDASPEC` records: `1` (version header), `6.<section>` (sequencing), `7.<section>` (data selection). For each
  record type and section in the zip, the version's local records are replaced; the template is never touched.
  Only batch versions (`UBEVER` of the project) have them, and the version needs its header record (create it
  with `jde_omw_version_create`). The old records are backed up (`.bin`: 4-byte length + record, repeated).
* `PODATA/<OBJECT>.<VERSION>.json`: processing option values `{"object", "version", "template", "format": "1",
  "items": [{"item", "name", "value", "set"}], "podata"}`. Members with `set` true get the given value, the others
  keep their stored value. A version without a processing option template gets the document's template (DSTNM);
  a version with another template is refused. The F983051 `PODATA` text is written and read back; the old
  template and text are backed up as JSON. A zip with only this member is accepted for batch (`UBEVER`) and
  interactive (`APPLVER`) versions of the project.

Result: `type`, `replaced_keys`, `records`, `processing_options` (`template`, `template_set`, `set`, `kept`),
`backups`. Versions are checked like objects (a custom object in the scope, or `OBJECT|VERSION` itself in the
scope); `XJDE*` / `ZJDE*` versions are refused.

### `jde_omw_generate_table`

Arguments: `project`, `table`. The table must be a `TBLE` of the project and must not exist in the database yet
(an existing table is never regenerated: that would drop its rows). Creates the table and its indexes in the
data source the environment maps it to. Notes when the table's header is missing from the path code.

### `jde_omw_udo_move`

Arguments: `project` (a `<BASE>_<NN>U` project that exists), `names` (UDO names or OMW names), `dry_run`. Moves
each UDO into the project before Request Publish, so the approval shares it there: add to the project, remove it
from the personal project and from projects the policy allows, then RequestCheckOut into the project (token,
checkout, and the user's record pointing at the project). Only records in status 02 (Editing) are moved; a UDO
that is only shared is reserved into the project. A token held by another project is refused. Afterwards: Request
Publish and approval, then promotion, by people.

### `jde_dd_create`

Arguments: `project` (the build project), `definition`:

```json
{"alias": "Y55DEMO1", "type": "String", "size": 2, "member": "DemoStatusCode", "alpha": "Demo Status Code",
 "row": "Demo status code", "column": ["Demo", "Status"], "upper": true, "allow_blank": true, "udc": "55|DM"}
```

`type` String / Char / Numeric (`size`, `decimals`, `display_decimals`) / Date. `member` is the C member name base
(unique). `udc` gives the UDC edit rule and the UDC search form; `edit_rule` `{"rule": "VALUE", "values": "YN"}`
(or `"Y N"`, `["Y", "N"]`) limits the values. Optional: `system_code` (default from the alias), `default`,
`glossary_group` (default `D`), `replace`. Writes F9200, F9202, F9203, F9210 (base language), then adds the item
(OMW type `DD`, id = alias). With `"replace": true` an item of the same project is replaced (old rows backed up as
JSON, local DD cache cleared); items of other projects are never touched. Glossary text and language rows are
not written.

### `jde_udc_create`

Arguments: `project` (the `N` project), `definition`:

```json
{"system_code": "55", "type": "DM", "description": "Demo Status", "code_length": 2, "numeric": false,
 "two_lines": false, "values": [{"code": "A", "description": "Active"},
                                {"code": "C", "description": "Closed", "special": "X", "hard_coded": true}]}
```

Writes F0004 and F0005 (codes right-justified in 10 characters, as the runtime looks them up), then adds the UDC
(OMW type `UDC`, id `SY|RT`). `replace` as for DD items.

### `jde_rows_write`

Arguments: `table` (F55-F59), `op` (`insert`, `update`, `delete`), `values` `{ALIAS: value}`, `key`
`{ALIAS: value}` (the leading key columns of the index), `index` (default 1). Stored formats apply (a business
unit is right-justified in 12 characters); dates `YYYY-MM-DD`; numbers as displayed. Insert needs every key column
and refuses a duplicate; update needs the full key and does not change key columns; delete with a partial key
deletes every matching row and returns them. Rows are written like an application writes them, so table event
rules run. The row layout comes from `<path code>\include64\<table>.h`.

### `jde_task_tree`

Arguments: `view` (task view id), `task` (a folder's task name), `depth` (default 2, at most 5). Without `view`,
the view of `task` is used, or the task views are listed.

### `jde_task_create`

Arguments: `project` (the `V` project), `definition`:

```json
{"view": "55", "parent": "G55DEMO", "dry_run": false,
 "tasks": [{"name": "G55DEMOT", "desc": "Demo menu", "type": "folder", "hide_roles": ["DEMOROLE"],
            "children": [{"name": "G55DEMOT10", "desc": "Work with demo", "type": "app", "app": "P55DEMO1",
                          "form": "W55DEMO1A"},
                         {"name": "G55DEMOT20", "desc": "Demo report", "type": "report", "app": "R55DEMO1",
                          "version": "DEMO0001", "prompt": "blind"}]}]}
```

`type` folder (07), app (01, launched blind) or report (02; `prompt` blind / version / values). Sequences follow
the parent's last child in steps of 10 unless `seq` is given. `hide_roles` writes variant rows that hide the task
for roles with a variant in the view. Each task gets an id from the task id function; the relationship takes the
view's releases. The tasks and relationships are added as `SE_TASK` / `SE_REL` objects. Existing task names are
refused. The web client caches menus: a new task may show there only after the menu cache is cleared.

## Limits

* OMW calls made: save, restore (object), add, remove (UDO move only), copy, create project, import. All others
  are refused, among them check-in, promote, status change, delete, transfer, checkout, export and project PAR
  loads.
* After an OMW import or restore, the JDB session is left to the process exit (freeing it then crashes the
  process although every change is committed). The result is written before the worker exits.
* The application ER validation that the client runs on save is not run after an application install.
* Only the base language of DD items and UDCs is written.
* The save location comes from the profile; it is not read from F98230.
