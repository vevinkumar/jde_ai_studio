# Provenance

Every external interface the product depends on, and where its definition comes from. Add a row before using a
new function, structure, table or format. Allowed sources:

* **Oracle documentation**: JD Edwards EnterpriseOne API reference and Tools guides.
* **Shipped headers**: C headers delivered with the E1 client (`system\include`, `<path code>\include64`).
* **Own data**: tables and files of the customer's own system, read through documented interfaces.

Interfaces without one of these sources are not used, except the extended features below. They are kept
pending pre-release review; each has a fallback that needs none of them.

## Extended features (pending pre-release review)

| Interface | Tools | How its definition was obtained | Switch | Fallback |
|---|---|---|---|---|
| `PTI.dll` OMW automation exports | `jde_omw_*` save, restore, add, copy, project create, UDO move | Named exports of the client DLL ([details](docs/provenance/runner-build.md)) | On with build mode; refuse single actions with `refused_actions` | The developer restores the PAR in OMW, or UI Automation of OMW's Restore |
| Orchestrator Studio services (`/jderest/studio/...`) | `jde_orch_import`, `jde_orch_run` | Requests the Orchestrator Studio's own web page sends, observed in the browser | `refused_actions`: `orch_import`, `orch_run` | Import on the Studio's Import page; test runs through the documented `/jderest/v3/orchestrator` service or in the Studio. [Details](docs/provenance/ais-orch.md) |
| Local web client launch (`localweb.dll` internals) and the web client's form event protocol | `jde_app_run` | Launch: analyzing `localweb.dll` (one named export; method and routine positions found by observation, kept per tools release). Form events: requests and answers of the web client's own pages, observed in the browser | Off unless the policy's `extended_features` lists `app_run` | The developer tests in the client; after deployment, the documented AIS form service (`jde_ais_form`). [Details](docs/provenance/runner-app.md) |
| BusBuild command-file link and `CompilER.dll` C generation | `jde_compile` | Analyzing `Busbuild.exe` and `CompilER.dll` (export inspection, observation, process monitoring of BusBuild) | Off unless the policy's `extended_features` lists `busbuild` | The developer builds in BusBuild, or UI Automation of BusBuild's own window (documented user actions). [Details](docs/provenance/runner-compile.md) |

Every other row in these pages comes from one of the allowed sources above.

Per-package details:
[runner development tools](docs/provenance/runner-dev.md) ·
[runner build tools](docs/provenance/runner-build.md) ·
[AIS and orchestrations](docs/provenance/ais-orch.md) ·
[application runs](docs/provenance/runner-app.md) ·
[compile and link](docs/provenance/runner-compile.md) ·
[jdekit](docs/provenance/jdekit.md) ·
[jdekit applications and versions](docs/provenance/jdekit-appl.md) ·
[Studio](docs/provenance/studio.md)

This page lists the core read tools.

## Kernel functions (`jdekrnl.dll`, `jdel.dll`)

| Function | Used for | Source |
|---|---|---|
| `JDB_InitEnv`, `JDB_InitUser`, `JDB_FreeUser`, `JDB_FreeEnv` | Attach to the signed-in session | JDB API reference |
| `JDB_OpenTable`, `JDB_OpenView`, `JDB_CloseTable`, `JDB_CloseView` | Open a table or business view, optional override data source | JDB API reference |
| `JDB_SetSelection`, `JDB_SelectKeyed`, `JDB_Fetch`, `JDB_GetTableColValue` | Filtered reads | JDB API reference |
| `JDBRS_GetTableSpecsFromHandle` | Column layout of an open table | Shipped headers (`JDEKSTRT.H`) |
| `ParseNumericString` | Numeric filter values | Math numeric API reference |
| `jdeUTime_FormatUTCSpecString` | UTime column values | Shipped headers |
| `jdeGetGlossaryText`, `jdeFreeGlossaryText` | Data dictionary glossary (optional) | Shipped headers |
| `jdeGetUsersEnvironmentName` | Environment of the attached session (optional) | Shipped headers |

## Structures

| Structure | Source |
|---|---|
| `DBREF` (including the native-alignment padding member) | `dbrefspec.h`, `JDENV.H` |
| `SELECTSTRUCT` | `JDEKSTRT.H` |
| `JDEDATE`, `MATH_NUMERIC` | `JDETYPES.H` |
| `TABLECACHE`, `MAINCOLUMN`, `COLUMNCACHE` (leading members) | `JDEKSTRT.H` |
| `JDEDB_CMP_*`, `JDEDB_ANDOR_*` constants | `db_defines.h` |

## Tables read

| Table | Purpose |
|---|---|
| F9210, F9202 | Data dictionary items and texts |
| F0004, F0005 | User defined code types and values |
| F9860, F9861, F983051 | Object librarian, object status per path code, versions |
| F98220, F98222 | OMW projects and their objects |
| F980011, F980021, F9862 | Cross reference, business function definitions |

## Windows

| Function | Used for | Source |
|---|---|---|
| `GetFileVersionInfoW`, `VerQueryValueW` (`version.dll`) | Tools release of the client kernel | Microsoft Win32 documentation |

## Protocols and services

| Interface | Used for | Source |
|---|---|---|
| WebSocket (RFC 6455) | Runner to Studio link | IETF RFC 6455 |
| HMAC-SHA256 (RFC 2104) | Signed commands, results and handshakes | IETF RFC 2104, Python `hmac` |
| Anthropic Messages API | Model provider `anthropic` | Anthropic API documentation |
| OpenAI Chat Completions API | Model provider `openai` (and compatible gateways) | OpenAI API documentation |
