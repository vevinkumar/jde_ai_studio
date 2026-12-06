# jdekit: the object kit

`jdekit` is pure Python (standard library only, any OS). It reads, writes, generates and checks JD Edwards
EnterpriseOne objects as PAR files, the archives OMW restores into a project. It never talks to JDE itself:
layouts of existing objects (tables, business views, data structures, data dictionary items) come from a
**SpecProvider** that the Studio fills from the runner (`jde_spec_export`, `jde_dd_item`).

Supported release: EnterpriseOne Tools 9.2.26 (PAR release `E920`).

## Entry points (`jdekit.api`)

| Function | Result |
|---|---|
| `build(kind, definition, specs)` | `BuildResult(kind, object, omw_type, par, files, summary, warnings, needs_build)` |
| `describe(par)` | `{"object", "type", "description", "summary", "events", "event_rules", ...}` plus `sections` (UBE), `forms` (APPL), `columns` / `indexes` (TBLE), `view` (BSVW), `members` (DSTR / GT), `functions` (BSFN / NER) |
| `diff(before, after)` | readable change review: event rules as a line diff, spec records with changed properties, texts, source files |
| `validate(par, specs, ref=None)` | `{"ok", "summary", "errors", "warnings", "info"}`; each finding `{"code", "where", "message"}` |
| `layouts_from_export(par, dd=None)` | `{"tables", "views", "ds"}` in SpecProvider shapes, from a spec export |
| `kinds()` / `definition_help(kind)` | the kinds and the full definition format of one kind (for the agent) |

`BuildError` (also `jdekit.errors.BuildError`) carries a message that says what to fix in the definition.

## Kinds

| Kind | OMW type | Builds | `needs_build` |
|---|---|---|---|
| `table` | TBLE | table spec + C headers (generate the database table after the restore) | no |
| `view` | BSVW | business view spec + header; joins (simple / left / right), distinct | no |
| `dstr` | DSTR | processing option template (`T...`, with tab texts) or business function data structure (`D...`, plus its typedef `.h` in `files`) | no |
| `gt` | GT | media object data structure | no |
| `bsfn` | BSFN | C business function: `.c` / `.h` from the OMW source templates (also in `files`), BUSFUNC specs, F9862 rows | yes |
| `ner` | BSFN (NER) | named event rule: one event rule spec per function | yes (no for `client_only`) |
| `ter` | TBLE | table event rules added to the table's PAR (`source_par_b64` or `table_definition`) | yes |
| `ube` | UBE | new report: page header, columnar / tabular sections, sorts, level breaks with totals, data selection, joins, database output, report header / footer, page footer, conditional sections, processing options, report interconnect, event rules | no |
| `ube_patch` | UBE | change a report in place: texts, report variables, columns, event rule edits (match / replace / delete / prepend / append / new event); untouched specs byte-identical | no |
| `ube_clone` | UBE | copy a report under a new name with new event rule keys | no |

Application and version kinds are added by their own modules (`builders/appl*.py`, `builders/version.py`), which
`builders/__init__.py` loads when present.

Every definition may carry `system_code` (default `55`), `project` (F9861), `user` and `workstation` (audit
columns), and `new_objects`: `{"tables": [...], "views": [...], "data_structures": [...]}`, definitions of objects
built in the same change; their layouts are used as if they existed (a view over a new table, an NER using a new
data structure). Business functions and NERs need `parent_dll` (the site's business function DLL); there is no
default.

## Event rule mini-language (`jdekit.er`)

Event rules are written one statement per line: `If` / `Else` / `End If`, `While` / `End While`, assignments
with Expression Manager expressions, Table I/O (`F0010.FetchSingle(1) BC F0006.CO = CO, VA x <- NAME`),
business function calls (`Func(D0000204) "00" -> SY, VA x <- EV01`, members by name or unique DD alias),
`Call Report`, data selection / sequence functions, Hide / Show, and every system function of the catalog
(`data/er_catalog.json`: names, argument counts, named argument values). Operands: `VA`, `BC`, `RV`, `RC`, `SV`,
`CO`, `SL`, `PO`, `RI`, `BF`, `TC`, literals, `<Blank>`, `<Null>`, `<Null Date>`; application operands (`FC`, `GC`,
`GB`, `QC`, `FI`, `TV`, `HC`, `TP`) work when the application generator fills the context. The full list is in
`definition_help("ube")` and `definition_help("ner")`.

`describe` renders every statement on one line in the same style; a report patch's `"match"` is such a line.

## SpecProvider shapes (`jdekit.specs`)

`table(name)`, `view(name)`, `ds(name)`, `dd(alias)`; see the module docstring. Types may be given in any common
spelling (`Character`, `Math Numeric`, `Date`, EVDT numbers ...); `jdekit.datatypes.er_type` normalizes them.
`dd` items may use the runner's keys (`data_type`, `size`, `c_name`). Missing column types are filled from the
data dictionary. `layouts.from_export` takes column types from a table header in the export (`include/<t>.h`),
else from the optional `dd` callable.

## Validation

Reports get the full check (names, record keys, ID counters, links, zip entry comments, variable scopes,
If / While nesting, comment length, Table I/O columns and keys, business function items, processing option
items, Do Custom Section targets, level-break triggers, total sources). Other types get the structural checks.
With `ref`, a copy that shares event rule keys with its source is an error (restoring it would overwrite the
source's event rules). Layout checks need the provider; without it they are reported as not checked.

## OMW project naming (`jdekit.naming`)

`projects(base, seq)`, `check(project, otype)`, `plan(base, seq, types)`, `next_sequence(base, existing)`,
`version_type(obj)`: objects that need a package build go to `<BASE>_<NN>`, interactive versions / UDCs / report
definitions to `<BASE>_<NN>N`, menus and tasks to `<BASE>_<NN>V`, user defined objects to `<BASE>_<NN>U`.

## Limits

* Generated PARs follow the OMW export layout of Tools 9.2.26; they are restored into a project, never checked in.
* Report tabular sections are generated without rows; section joins without level breaks.
* Table columns: String, Char, MathNumeric, Date.
* Processing option templates: one tab.
* `describe` of a business function / NER names data structure members by item id (the data structure is not part
  of the PAR).
