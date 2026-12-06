# Application runs and compiling (packages `app`, `compile`)

Two runner tools that remove manual steps from the development loop:

* `jde_app_run` runs an application form headless on the client's development web client, with the **local specs**
  of the path code, so new or changed applications can be tested before check-in.
* `jde_compile` builds C business functions, NERs and table event rules on the client, as BusBuild does.

Both are **extended features** and are off by default. See [PROVENANCE.md](../PROVENANCE.md) and the
details in [runner-app](provenance/runner-app.md) and [runner-compile](provenance/runner-compile.md) before
switching them on.

## Switching them on

Policy (owned by the CNC administrator):

```json
{
  "mode": "build",
  "write_environments": ["DV920"],
  "extended_features": ["app_run", "busbuild"]
}
```

A tool whose feature is not listed is not offered to the Studio and is refused if called. Both tools are write
tools: build mode, the signed-in environment must be a write environment, and the Studio asks for approval.

Profile:

```json
"compile": {"vcvars": "C:\\Program Files\\Microsoft Visual Studio\\2022\\Professional\\VC\\Auxiliary\\Build\\vcvars64.bat"},
"app_run": {"proxy": "system", "timeout_seconds": 180}
```

`compile.vcvars` is required. `app_run` is optional. The client needs jde.ini `[LOCALWEB]` pointing at the
development web server (as for running applications from the fat client), and Visual Studio for compiling. Raise
the profile's `runner.job_timeout_seconds` to at least 900 for long builds.

## `jde_app_run`

Arguments: `application` (`P55DEMO1`, or `P55DEMO1_W55DEMO1A`), `form`, `version`?, `steps`, `expect`?,
`max_rows`? (20), `state_after_each_step`?.

| Step | Shape |
|---|---|
| Type into a field or choose a combo item | `{"action": "set", "control": "Company_CO", "value": "00007"}` (the control's title) |
| Check box, radio button | `{"action": "click", "control": "Active Only"}` |
| Button, toolbar, form or row exit | `{"action": "press", "button": "Find"}` (label, or a control id such as `0_5`) |
| Select a grid row | `{"action": "select", "row": 0}` or `{"action": "select", "row": "00007"}` (index or a cell text) |
| Edit a grid cell | `{"action": "cell", "row": "new", "column": "Name", "value": "Gamma"}` |
| Hyperlink cell | `{"action": "link", "row": 0, "column": "Order"}` |
| Tab page | `{"action": "tab", "tab": "Additional"}` |
| Tree node | `{"action": "expand", "row": "Parent"}`, `collapse` |
| Attachments, saved query, asynchronous events | `{"action": "attachments"}`, `{"action": "query", "name": "My query"}`, `{"action": "parallel"}` |

`expect`: `rows`, `min_rows` (grid rows over all grids), `text` (substrings of the result), `row_with`
(`[{"Company": "00007"}]`: some row has these values), `no_errors`.

Result: `opened` (state when the form opened: control values, buttons and exits, grids, tab pages), `steps` (form
after each step, errors), `final`, `forms` (forms visited), `problems`, `passed`. A step that fails stops the run
and is reported with the state at that point. Pressing OK on an entry form saves data in the development
environment. The run signs off afterwards.

The launch is tied to the tools release (`webclient/launch.py`, `LAYOUTS`); other releases are refused until
they are checked.

## `jde_compile`

Arguments: `members` (up to 20 names: `B55...` C business functions, `N55...` NERs, `F55...` tables with event
rules; all in the confirmed scope and in one library), `compile`? (false: relink only).

1. A separate process with the kernel session checks the environment and scope, reads F9860 (type, NER or C,
   library), and generates the C source of NERs and table event rules.
2. The tool compiles each member with `cl` (BusBuild's flags) and relinks the library with BusBuild's command
   file, reading BusBuild's Build Output pane through UI Automation.

Result: `ok`, `members` (kind each), `generated`, `compiled` (compiler output), `link` (`status`, `relinked`,
`output`, `backup`, `hint`). The library is copied to `work/files/compile_backup` first (newest three kept).

The link fails with LNK1104 when a running program has the library loaded (an application or tool in the client
that called the function): close it and build again. A message box in BusBuild (for example a missing object)
ends the build with status `dialog`.
