# Runner: development tools

Read tools for developing on the fat client, and two write tools that run code in the write environment. They
run in the runner's worker process through the signed-in E1 session (see [architecture](architecture.md)).

| Tool | Audience | Access | Use |
|---|---|---|---|
| `jde_bsfn_info` | agents | read | Business function signature |
| `jde_spec_export` | Studio | read | An object's specs from central objects as a PAR-shaped zip |
| `jde_central_get` | Studio | read | The checked-in PAR of an object (OMW repository) |
| `jde_versions` | agents | read | Versions, processing option values, data selection |
| `jde_logs` | agents | read | Runtime log settings, log files, log entries |
| `jde_bsfn_call` | agents | write (`bsfn_call`) | Call a business function |
| `jde_ube_launch` | agents | write (`ube_launch`) | Run a report version on this client |
| `jde_ube_jobs` | agents | read | Recent batch jobs and local runs |
| `jde_ube_output` | Studio | read | An output file of a local run |

Binary results carry `size`, `sha256` (hex, of the decoded bytes) and the content as base64 (`par_b64`,
`data_b64`); the limit is 25 MB per file.

## Read tools

### `jde_bsfn_info`

Arguments: `function` (case-sensitive name, as in F9862).

Result: `function`, `object` (the source member, e.g. `B55DEMO1`), `description`, `ds_template`, `header`,
`callable`, `parameters` with `name`, `alias`, `type`, `length`, `decimals`, `required`, `io` (`I`, `O`, `IO`) and
`c_type`. Types and order come from the C header (struct `tagDS<template>`), searched in this order:
`<member>.h` in the profile's `dev.include_dirs`, then in `<client>\<pathcode>\include` and `include64`, the
system headers in `<client>\system\include`, every header of the include folders, and finally the `include` files
of the checked-in PAR in central objects. The data structure spec adds alias, required flag and in/out; the data
dictionary adds length and decimals. Without a header the parameters come from the spec alone and `callable` is
false.

### `jde_spec_export` (Studio)

Arguments: `object`, `type` (`UBE`, `APPL`, `TBLE`, `BSVW`, `BSFN`, `DSTR`; default from F9860, `GT` counts as
`DSTR` and `NER` as `BSFN`), `pathcode` (default: the signed-in environment's path code), `versions` (reports: also
the version-level records).

Reads the spec tables of `Central Objects - <PATHCODE>` and returns a zip with `specs.zip` (one XML file per spec
record, in PAR layout: `RDASPEC/`, `RDATEXT/`, `FDASPEC/`, `FDATEXT/`, `SVRHDR/`, `SVRDTL/`, `DDTABL/`, `DDCLMN/`,
`DDKEYH/`, `DDKEYD/`, `BUSVIEW/`, `BUSFUNC/`, `DSTMPL/`, `POTEXT/`, `GBRLINK/`, `GBRSPEC/`), `export.json` and a
minimal `manifest.xml`. Business functions and NERs also get the checked-in `.c`/`.h` files (`source/`,
`include/`, `source64/`, `include64/`). The spec XML is written as stored; the zip is for reading and comparing,
not for importing into OMW. Entry times are fixed, so the same specs give the same bytes and hash. Result:
`object`, `type`, `pathcode`, `datasource`, `par_b64`, `sha256`, `size`, `files`, `counts`, `warnings`, `source`.

Only checked-in objects are in central objects.

### `jde_central_get` (Studio)

Arguments: `object`, `type` (echoed), `pathcode`. Returns the PAR that the last check-in wrote to the OMW repository
(F98780R) of the path code's central objects, for the release `omw.release` (default `E920`): `par_b64`,
`sha256`, `files` (outer entries, and `specs.zip/<member>` for the spec files), `source`, `repository_user`,
`repository_updated`. Nothing is checked out and no token is taken.

### `jde_versions`

Arguments: `object` (report or application), `versions` (only these), `po`, `data_selection`, `pathcode`.

Lists the versions (F983051: title, user, dates, PO template). With `po` each version gets its processing option
values: member item, name, alias, type and value (dates as `YYYY-MM-DD`, blank numbers `0`). With
`data_selection` each report version gets its data selection per section as readable lines, for example
`BC F55DEMO1.CO = "00001" Or`, from the checked-in report specs: the version's own record when it has one
(`source: version`), otherwise the template's (`source: template`). A version that exists only on this client
shows the template's selection. Details are given for at most 20 versions; name the versions you need.

### `jde_logs`

Arguments: `action` (`settings`, `files`, `show`), `file`, `grep` (regular expression, case-insensitive),
`since` (`30m`, `2h`, `1d` or an ISO time), `errors`, `debug`, `all`, `max_entries`, `max_items`.

* `settings`: logging settings from `jde.ini` (`[DEBUG]` Output, JobFile, DebugFile, LEVEL, KeepLogs; `[UBE]`
  UBEDebugLevel, UBESaveLogFile) and the log folders.
* `files`: log files in the log folder and the print queue, newest first (empty files with `all`).
* `show`: entries of `jde.log` (and the `jde_<pid>` logs; the `jdedebug` logs too with `debug`), or of one file
  named with `file` (a name from `files`, e.g. a UBE log), sorted by time; the last `max_entries` (default 200).
  Only the last 32 MB of a large file are read.

The tool never changes `jde.ini`. Turning debug logging on or off is done by a person in the client.

## Write tools

Both need the policy mode `build`, an action that the policy does not refuse, and the signed-in environment in the
policy's `write_environments`.

### `jde_bsfn_call`

Arguments: `function`, `inputs` (`{member name or data item alias: value}`; numbers as text, dates `YYYY-MM-DD`
or `MM/DD/YYYY`; stored formats apply, e.g. right-justified codes). The data structure is built from the header (see
`jde_bsfn_info`) and the function runs with `jdeCallObject` in the signed-in session. Result: `return_code`
(0 success, 1 warning, 2 error), `result`, `outputs` (every member after the call), `errors` (code, member id,
level, subtext and the message title from F9203), `seconds`.

### `jde_ube_launch`

Arguments: `report`, `version`. Runs the version on this client (data source `LOCAL`) with its saved processing
options, data selection and sequence, and the local specs, and waits for the end of the run. Result: `job` (the
local run, `<report>_<version>_D<yymmdd>_T<time>`), `status` (`done`, `done_without_output`, `failed`),
`return_code`, `seconds`, `outputs` (new print queue files).

The run must end within the runner's job limit (`runner.job_timeout_seconds`); otherwise the worker, and the run
with it, is stopped. Every launch is recorded in the runner's work folder (`files/ube_launches.jsonl`) at its start
and end, so `jde_ube_jobs` shows a launch that was stopped ("no end recorded") together with any files it wrote.
Raise the limit for long reports.

### `jde_ube_jobs`

Arguments: `report`, `version`, `max_rows` (default 20), `days` (server jobs, default 7). Returns `server` (F986110
rows of the batch server's data source `ube.batch_datasource` with status words, newest first), `local` (print
queue files grouped by run) and `launches` (runs started by `jde_ube_launch`).

### `jde_ube_output` (Studio)

Arguments: `job` (a run from `jde_ube_jobs`; with `kind` `pdf`, `csv`, `txt`, `xml` or `log`; default PDF, then
CSV) or `file` (a print queue file name). Returns `file`, `data_b64`, `sha256`, `size`. Output of server jobs stays
on the server.

## Settings

| Profile key | Default | Meaning |
|---|---|---|
| `client.system_bin` | | The client's `system\bin64`; its grandparent is the client folder (path code `include` folders, `system\include`, `logs`, `PrintQueue`) |
| `ube.print_queue` | `<client>\PrintQueue` | Local print queue |
| `ube.batch_datasource` | none | Data source of the batch server's job table (F986110), for `jde_ube_jobs` |
| `omw.release` | `E920` | Release of the repository rows read by `jde_central_get` and the header lookup |
| `dev.include_dirs` | none | Extra folders searched first for business function headers |
| `dev.central_datasource` | `Central Objects - {pathcode}` | Name pattern of a path code's central objects data source |
| `dev.jde_ini` | `%SystemRoot%\jde.ini` | The client's `jde.ini` |

The local policy's `allowed_datasources` applies to every data source these tools name: central objects
(`jde_spec_export`, `jde_central_get`, `jde_versions` with data selection, and the header lookup in the checked-in
PAR) and the batch data source. Add `Central Objects - *` and the batch data source to use them.

## Limits

* Business function members of other C types than `JCHAR`, `JCHAR[n]`, `MATH_NUMERIC`, `JDEDATE`, `ID`, `int`,
  `BOOL`, `long`, `short` and pointers are refused; pointers cannot be set.
* Processing option values and data selection are read, not changed.
* `jde_ube_launch` runs on this client only; it does not submit to a batch server.
