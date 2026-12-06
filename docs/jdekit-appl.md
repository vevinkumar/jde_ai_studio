# jdekit: interactive applications and versions

Generators for interactive applications (OMW type `APPL`) and for batch and interactive versions. They are
called through `jdekit.api.build(kind, definition, specs)` like every other jdekit generator; the Studio exposes
them through `jde_build_help` / `jde_build` and installs the result with `jde_install`.

| Kind | Result (`BuildResult`) | Installed with |
|---|---|---|
| `appl` | a new application: PAR `APPL_<P>_60_99.par`, object `P55DEMO1`, type `APPL` | `jde_omw_restore_par` |
| `appl_patch` | the changed application PAR (same object) | `jde_omw_restore_par` |
| `appl_clone` | a copy under a new name | `jde_omw_restore_par` |
| `ube_version` | version specs zip, object `R55DEMO1\|VER0001`, type `UBEVER` | `jde_omw_version_specs` |
| `appl_version` | version specs zip, object `P55DEMO1\|VER0001`, type `APPLVER` | `jde_omw_version_specs` |

`definition_help(kind)` returns the full definition format with examples; this page summarises it.

Modules: `jdekit/src/jdekit/builders/appl.py`, `appl_patch.py`, `appl_clone.py`, `version.py`.

## Layouts

Every layout comes from the `SpecProvider` (`specs.view()`, `specs.table()`, `specs.ds()`, `specs.dd()`):

* business view columns of `view` / `grid_view` (types and lengths; missing lengths come from the data dictionary),
* the view's `primary_keys` (header/detail join; else the primary index of its primary table),
* the processing option template (`po_template`, PO operands and version values),
* data structures of forms in other applications (Call Form targets) and of business functions,
* data dictionary items for non-database fields, columns, form variables and patch interconnect members.

Objects created in the same change can be given in `new_objects` (`tables`, `views`, `data_structures`), as for
every jdekit kind. Unknown layouts stop the build with a message that names the missing object.

## `appl`: new application

```json
{"name": "P55DEMO1", "description": "Demo Rows", "po_template": "T55DEMO1",
 "forms": [
  {"type": "find_browse", "name": "W55DEMO1A", "title": "Work With Demo Rows", "view": "V55DEMO1",
   "filters": [{"name": "Company", "table": "F55DEMO1", "dd": "CO", "label": "Company"}],
   "columns": [{"table": "F55DEMO1", "dd": "MCU", "title": "Business\nUnit", "name": "BusinessUnit"}],
   "events": {"post_dialog_is_initialized": ["Press Button(HC Find)"]},
   "object_events": {"HC Select": {"button_clicked": ["Call Form(P55DEMO1, W55DEMO1B) GC BusinessUnit -> szMCU"]}}},
  {"type": "fix_inspect", "name": "W55DEMO1B", "title": "Demo Row Revisions", "view": "V55DEMO1",
   "fields": [{"table": "F55DEMO1", "dd": "MCU", "label": "Business Unit", "required": true}],
   "interconnect": [{"field": "szMCU", "dd": "MCU", "size": 12, "bc": "F55DEMO1.MCU"}]}]}
```

Form types: `find_browse`, `search_select`, `headerless_detail`, `header_detail` (with `grid_view`),
`fix_inspect`, `message`, `power_browse`, `power_edit`, `browse_subform`, `edit_subform`, `header_subform`,
`parent_child`. The first form is the entry point and cannot be a subform. Subforms (`S...`) are hosted by
power forms through `subforms` (proxy controls, `map` = parent operand `->` / `<-` / `<>` subform member).

Per form: standard `buttons` and custom `exits` (form or row menu), `filters` and `fields` (edit, check box,
radio group, combo box; associated description; visual assist; data dictionary overrides), `tabs`, grid
`columns` (edit, check box, combo, hyperlink, icon, hidden, non-database, tree column), `text` and
`push_buttons` (message forms and subforms), `interconnect` (form data structure, optionally mapped to view
columns), `variables` (`frm_*`), `text_variables`, `options` / `grid_options` / `grid_style` / `tree_options`,
`events` (form events) and `object_events` (`FC`, `GC`, `HC`, `PB`, `TP` objects and `Grid`).

Event rules use the jdekit event rule language (see [jdekit](jdekit.md)) with the application operands `FC`,
`GC`, `GB`, `QC`, `FI`, `TV`, `HC`, `PB`, `TP`, `VA frm_*`, `PO`, `BC` (assignable in applications) and the
statements `Press Button`, `Call Form`, `Notify Child`, `Trigger Default Child Action`, `Hide Subform` /
`Show Subform`, `Notify Parent` / `Update Parent`, `Suppress Default Visual Assist Form`, `Media Object
Structures` and every application system function of the catalog.

Generated layout:

* object ids: grid 1 (20 on a subform), hyper control, hyper items, then filters / fields, statics, tab control and
  pages, push buttons, subform proxies, group box, text variables, grid columns; `NextObjectId` follows;
* text ids from 2000 (2000 = the application description), `NextTextId` follows;
* the processing option template is written to `FDAApplication`, `SVRHDR` and F9860 `SIMID1`;
* `media_object_header` / `media_object_detail` events set the form's attachment style bits;
* F9865 has one row per form (entry point flag on the first form); F9861 `SIPID` is `P98220W`.

Warnings (`BuildResult.warnings`) report type mismatches in mappings and grid loop mistakes (a `GB` read after
`Get Grid Row` without `Copy Grid Row To Grid Buffer`, row 0).

## `appl_patch`: change an existing application

```json
{"source_par_b64": "<PAR of P55DEMO1>",
 "texts": {"2024": "Work With Demo Rows"},
 "forms": {"W55DEMO1A": {
    "variables": [{"name": "frm_mnCount", "dd": "MATH01"}],
    "filters": [{"name": "DocType", "table": "F55DEMO1", "dd": "DCTO", "label": "Doc Type",
                 "top": 9, "label_left": 340, "edit_left": 445}],
    "er": [{"object": "Grid", "event": "row_is_selected", "append": ["VA frm_mnCount = GC Amount"]}]},
   "W55DEMO1B": {
    "fields": [{"name": "Notes", "dd": "DL02", "label": "Notes", "top": 300, "label_left": 13, "edit_left": 115}],
    "interconnect": [{"dd": "DL01", "bc": "F55DEMO1.DL01"}]}}}
```

* Untouched spec files keep their bytes, zip dates and comments; the outer members (F9860, F9861, F9865,
  manifest) are kept; existing event rule keys are kept.
* New filters and fields need a free position (`top`, `edit_left`, `label_left`); overlaps are refused.
  Without `table` a field is a non-database item typed from the data dictionary.
* New interconnect members are added before any event rules of the patch are compiled, so a `Call Form` in
  another form of the same patch can pass them.
* `er` edits: `append` / `prepend` (the event is created when missing), `match` + `er` (replace; the line
  `<<statement>>` keeps the matched statement), `match` + `delete`, or `er` alone for a new event. `match` takes
  one statement exactly as `describe()` shows it.
* Names of existing objects: `FC` / `GC` = the override text without non-word characters, else the data
  dictionary description, or the data dictionary alias; `HC` = the standard button name or the exit label;
  `PB` = push button label; `TP` = tab page title. Names given in the original definition are not stored in the
  specs.
* Subforms (`S...`) can be patched like forms.

## `appl_clone`: copy an application

```json
{"source_par_b64": "<PAR of P55DEMO1>", "name": "P55DEMO2", "description": "Demo Rows copy",
 "forms": {"W55OTHERA": "W55DEMO2Z"}}
```

The source must be an OMW save or repository PAR (with F9860 / F9861). Forms named after the application are
renamed automatically (`W55DEMO1A` -> `W55DEMO2A`); others need `forms`. Every event rule spec gets a new key.
Calls to other applications, the processing option template and texts are not renamed; `title` replaces the
texts equal to the old description.

## `ube_version`: batch version overrides

```json
{"report": "R55DEMO1", "version": "VER0001", "from": "XJDE0001", "description": "Company 00001 only",
 "sections": [{"id": 1, "view": "V55DEMO1", "data_selection": "BC F55DEMO1.CO = \"00001\"",
               "sort": [["F55DEMO1", "MCU", "break"], {"column": "F55DEMO1.DL01", "order": "D"}]}],
 "po_template": "T55DEMO1", "po": {"szDefaultCompany_CO": "00001"}}
```

The version must exist first: create it with `jde_omw_version_create` (the summary's last line names the call).
The specs zip holds, per section, the data selection (`RDASPEC/<R>.<V>.7.<section>.0.0.0.xml`; `""` = all
rows) and the sequencing (`RDASPEC/<R>.<V>.6.<section>.<n>.0.0.xml`, n = 1 header then one per key, level
breaks and descending keys). Data selection conditions are `BC <table>.<dd> <op> <literal / <Blank> / <Null> /
<Null Date>>` joined with `And` / `Or`. With `source_par_b64` (the report's PAR) the sections are checked and the
section view and processing option template default from it.

## `appl_version`: interactive version processing options

```json
{"application": "P55DEMO1", "version": "VER0001", "from": "ZJDE0001", "po_template": "T55DEMO1",
 "po": {"szDefaultCompany_CO": "00002", "jdAsOfDate_UPMJ": "2026-12-31"}}
```

## Processing option values (`PODATA/<OBJ>.<VER>.json`)

Both version kinds put processing option values into the specs zip as one JSON member:

```json
{"object": "R55DEMO1", "version": "VER0001", "template": "T55DEMO1", "format": "1",
 "items": [{"item": 1, "name": "szDefaultCompany_CO", "alias": "CO", "type": "String", "value": "00001", "set": true},
           {"item": 2, "name": "cSuppressAutoFind_EV01", "alias": "EV01", "type": "Char", "value": " ", "set": false}],
 "podata": "00001| \u00001|T55DEMO1|1|2\u0000\u0000"}
```

`podata` is the F983051 `PODATA` text with every member (blank String / Character / Date `" "`, blank Math
Numeric `"0"`, dates `YYYYMMDD`). An installer keeps the stored value of every member whose `set` is false and
writes the template name to `DSTNM`. Values are checked against the template: member names or item numbers,
String / Character length, numbers, dates (`YYYYMMDD`, `YYYY-MM-DD`, `MM/DD/YYYY`), no `|`.

## Limits

* XJDE / ZJDE versions are refused; version names are 1-10 letters or digits.
* Combo boxes cannot be filters; check boxes cannot be filters (use a radio group).
* External forms, wizard forms, subform tab pages, tree controls other than parent/child grids and events such
  as mouse hover or form service requests are not generated.
* `Call Form` supports the version `Undefined` only.
* The runner's `jde_omw_version_specs` installs both parts: `RDASPEC` records of batch versions (the version must
  be in the project as UBEVER) and the `PODATA` member, for batch (UBEVER) and interactive (APPLVER) versions.
* Generated PARs are checked offline (structure, references, event rule compilation). Loading into OMW, form
  runtime behaviour and version runs need a client.
