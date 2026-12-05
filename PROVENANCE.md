# Provenance

Every external interface the product depends on, and where its definition comes from. Add a row before using a
new function, structure, table or format. Allowed sources:

* **Oracle documentation**: JD Edwards EnterpriseOne API reference and Tools guides.
* **Shipped headers**: C headers delivered with the E1 client (`system\include`, `<path code>\include64`).
* **Own data**: tables and files of the customer's own system, read through documented interfaces.

Interfaces without one of these sources are not used.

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
