# AIS tools and orchestrations (package `ais-orch`)

The runner talks to the development AIS server over HTTP(S) for three jobs: running application forms (form
service requests, which replace headless application runs for testing), importing orchestrations into the
Orchestrator Studio, and test-running them. `jdekit.orch` builds and checks the Orchestrator Studio import zips.
Design guidance for orchestrations is in [orchestration-guide.md](orchestration-guide.md).

## Setup

Profile section `ais`:

| Key | Required | Meaning |
|---|---|---|
| `url` | yes | Base URL of the **development** AIS server, e.g. `https://ais-dev.example.test:9300` (no path) |
| `user` | yes | E1 user the runner signs on as (normally the developer) |
| `environment` | no | AIS (web) environment, e.g. `JDV920`. Default: the AIS server's default environment |
| `role` | no | Sign-on role (default `*ALL`) |
| `timeout_seconds` | no | Per call, 5-900 (default 120) |
| `allow_http` | no | Allow a plain `http://` URL to a host other than localhost (default false: the password would cross the network unencrypted) |
| `proxy` | no | `system` (default: the system proxy settings) or `none` |
| `ca_file` | no | Extra CA bundle (PEM) for an AIS server with an internal certificate |

Save the password once, in a terminal on the developer's machine:

```
python -m jde_runner ais-login --profile my.profile.local.json --policy my.policy.local.json
python -m jde_runner ais-check --profile my.profile.local.json --policy my.policy.local.json
```

`ais-login` asks for the password (`getpass`) and stores it in Windows Credential Manager as a generic credential
named `JDE AI Studio/AIS/<USER>@<url>`. The password is handed out only for that exact URL and user, never written
to a file, and never accepted as a tool argument. `ais-check` prints the `jde_ais_check` result and exits 1 when
the check fails.

## Tools

All four tools use HTTP only (`kernel=False`); none opens the E1 kernel session.

| Tool | Audience | Access (action) | Use |
|---|---|---|---|
| `jde_ais_check` | agents | read | AIS reachable, release, default environment, whether writes are allowed there, sign-on test |
| `jde_ais_form` | agents | write (`form_request`) | Run an application form: set values, press buttons, select or edit grid rows, return controls |
| `jde_orch_import` | Studio | write (`orch_import`) | Import an Orchestrator Studio zip into the development Studio, verify every object |
| `jde_orch_run` | agents | write (`orch_run`) | Test-run an orchestration as the Studio's Run Orchestration does, optionally checking outputs |

### Write environment check

Every write tool, before it signs on:

1. refuses an `ais.environment` that is not a policy write environment;
2. reads `GET /jderest/defaultconfig` and refuses an AIS server whose default environment is not a write
   environment (so a profile pointing at a production AIS server cannot write);
3. signs on (default environment when none is configured) and refuses, after signing off again, when the
   environment AIS reports is not a write environment.

AIS uses web environment names: `JDV920` matches a policy write environment `DV920` (a leading `J` is dropped for
the comparison). Policy mode `build` and the policy's `refused_actions` apply as for every write tool.

### `jde_ais_form`

Arguments: `form` (`P01012_W01012B`), `version` (default `ZJDE0001`), `actions` (in order), `return_controls`
(`"54|1[19,20]"`), `max_rows` (1-1000, default 100), `find_on_entry`, `form_inputs` ({interconnect ID: value}),
`service_action` (`C`, `R`, `U`, `D`).

| Action | Shape |
|---|---|
| Set a value | `{"command": "SetControlValue" \| "SetQBEValue" \| "SetComboValue" \| "SetRadioButton" \| "SetCheckboxValue", "control": "54", "value": "C"}`; QBE columns as `"1[19]"` |
| Press a button | `{"command": "DoAction", "control": "15"}` |
| Select a grid row | `{"command": "SelectRow" \| "UnSelectRow", "grid": "1", "row": 0}` |
| Select all rows | `{"command": "SelectAllRows" \| "UnSelectAllRows", "grid": "1"}` |
| Edit or add a grid row | `{"command": "SetGridRow", "grid": "1", "row": 2, "cells": {"24": "value"}}`; leave `row` out to insert a row |

The runner sends a documented form service request (`POST /jderest/v2/formservice`, output type `GRID_DATA`, alias
naming) after a v2 token request and signs off afterwards. Result: `forms` (per returned form: `fields`
`{z_<ALIAS>_<id>: {title, value}}`, `grid` `{columns, rows, records, more_records}`, `errors`, `warnings`),
`current_app`, `sys_errors`, `has_errors`. A form that saves (OK on an entry form) changes data in the development
environment; the Studio asks for approval first.

### `jde_orch_import` (Studio only)

Arguments: `zip_b64`, `sha256` (of the decoded zip; a mismatch refuses), `overwrite`, `dry_run`.

* The zip may hold only XML files under `Orchestrations/`, `ServiceRequests/` and `Rules/` with an
  `Orchestration`, `ServiceRequest` or `Rule` root. The Studio lints it with `jdekit.orch.lint` before sending it.
* Every UDO name (or its OMW name) must be in the confirmed scope (`jde_scope_set` names, patterns allowed, e.g.
  `DEMO_*`).
* It signs on to the Studio services, uploads the zip, and imports what the Studio marks *ready to submit*; with
  `overwrite` also objects that exist as the user's own records. Objects that exist only as shared (published)
  records, or that cannot be updated at their status, are skipped with the reason: reserve them in the Studio
  first. `dry_run` uploads, reports `would_import`, and imports nothing.
* It reads every imported object back under the OMW name the Studio gave it and checks that each Groovy script
  arrived (`verify`). The Studio numbers new objects itself: `renamed` lists `{name, built, studio}`; put those
  names into the definition before the next build. `ok` is false when an object is missing or a script did not
  arrive (the Studio silently keeps its default script for a script it cannot take).

Imported objects are personal UDOs of the signed-in user. Then: test (`jde_orch_run`, the developer in the Studio;
Refresh Cache in the Studio after a re-import), move the UDOs into the UDO project (`jde_omw_udo_move`), and
Request Publish in the Studio (manual). The runner never publishes, reserves, deletes or clears caches.

### `jde_orch_run`

Arguments: `name`, `inputs` ({input: value}), optional `expect` ({output: value | `"~regex"` | `{"count": n}` |
`{"min_count": n}`}) and `status` (expected `jde__status`, default `SUCCESS` when `expect` is given). The name must
be in the confirmed scope. It runs the signed-in user's version as the Studio does
(`/jderest/studio/client/orchestrator/<name>`). Result: `status`, `seconds`, `response` (outputs plus
`jde__status`), and with `expect` also `passed` and `problems`. A test run is a real run: form requests, business
functions and reports in the orchestration change data. AIS may serve a cached older version until Refresh Cache.

## `jdekit.orch`

```python
from jdekit import orch
zip_bytes = orch.build(definition)        # DefinitionError lists every problem (definition and lint errors)
orch.lint(zip_bytes)                      # {"errors", "warnings", "objects"}
orch.inspect(zip_bytes)                   # entries, orchestrations (inputs, steps, outputs), requests, rules
orch.definition_help()                    # the definition format, for the agent
orch.objects(definition)                  # UDO names and OMW names, for the scope card
```

`build(definition, timestamp=None)` writes the XML shape the Studio exports (Tools 9.2.x) with directory entries
and fixed zip dates; the same definition and timestamp give the same bytes. OMW names may be left out: build
assigns placeholders `ORC_/SRE_/RUL_<yymmdd>9001CUST...` (the Studio renumbers new objects anyway). Groovy scripts
are part of the definition (`script` holds the source text). Examples: `jdekit/tests/fixtures/orch_*.json`.

## Limits

* Form requests run one form per request (no application stack across forms); the request is stateless.
* Connectors, notifications, schedules, cross-references and white lists are not generated; zips built in the
  Studio can still be linted and imported.
* Control IDs of forms and data structure member IDs of business functions come from the form and data structure
  specs (or the Studio); the tools do not discover them.
