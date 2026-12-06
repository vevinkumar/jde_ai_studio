# Provenance: build tools (runner-build)

External functions, structures, tables and formats used by `runner/src/jde_runner/kernel/omw.py`,
`kernel/omw_jdb.py`, `kernel/omw_par.py`, `naming.py` and `features/omw.py`, `ddudc.py`, `rows.py`, `tasks.py`.
Functions and structures already listed in [PROVENANCE.md](../../PROVENANCE.md) for the core runner
(`JDB_InitEnv` ... `JDB_Fetch`, `DBREF`, `SELECTSTRUCT`, `MATH_NUMERIC`, `JDEDATE`) are not repeated.

## OMW automation (`PTI.dll`)

`PTI.dll` is an **export of the E1 fat client** (OMW automation used by the client's own OMW
programs). Each call takes wide strings and returns 0 on success. The runner allows only the calls below.

| Function | Used for | Source |
|---|---|---|
| `ptiOMWSaveObjectFromProject(project, object, type, release)` | OMW save | Client export (`PTI.dll`) |
| `ptiOMWRestoreObjectToProject(project, object, type, release)` | Local specs from the save location | Client export (`PTI.dll`) |
| `ptiOMWAddObjectToProject(project, object, type, release)` | Add objects, versions (`OBJ\|VER`), DD items, UDCs (`SY\|RT`), tasks (`SE_TASK`, `SE_REL`), UDOs | Client export (`PTI.dll`) |
| `ptiOMWRemoveObjectFromProject(project, object, type, release)` | UDO move: leave the personal project | Client export (`PTI.dll`) |
| `ptiOMWCopyOLObject(project, from, to, description, type, release, sy, syr, funo)` | Copy an object | Client export (`PTI.dll`) |
| `ptiOMWCreateSimpleProject(project, description, type, severity, sy, release, due, cc1..cc10)` | New project | Client export (`PTI.dll`) |
| `ptiOMWImportObjectToProject(project, object, type, release)` | Import a business function PAR from F98780US | Client export (`PTI.dll`) |
| Refused names: `ptiOMWCheckInObjectFromProject`, `ptiOMWLoadProjectFromPAR`, `ptiCALoadProjectFromPAR`, `ptiOMWPromoteObjectsinProject`, `ptiOMWChangeProjectStatus`, `ptiOMWDeleteOMWObject`, `ptiOMWRollbackProjectFromF96700R`, `ptiOMWRestoreProjectFromF96700R` | Never called | Client export (`PTI.dll`) |

## Kernel functions (`jdekrnl.dll`, `jdel.dll`)

| Function | Used for | Source |
|---|---|---|
| `JDB_FetchKeyed`, `JDB_InsertTable`, `JDB_UpdateTable`, `JDB_DeleteTable` | Keyed reads and row writes | JDB API reference |
| `JDB_CreateTable` | Generate a table and its indexes | JDB API reference |
| `JDB_SetBLOBSize` | Blob buffer of the F983051 PODATA update | JDB API reference; shipped headers |
| `jdeGetEnvironmentPathCode` | Path code of the signed-in environment | Shipped headers |
| `jdeUTime_SetCurrentTime` | UTime of the F98780US import row | Shipped headers (UTime API) |
| `FormatMathNumeric` | Numeric column values as text | Math numeric API reference |
| `jdeCreateBusinessFunctionParms`, `jdeFreeBusinessFunctionParms`, `jdeCallObject` | Call GetAuditInfo, GetUID, RequestCheckOut | Business function API reference; shipped headers |
| `jdeSpecOpenLocal`, `jdeSpecOpenRepository`, `jdeSpecOpenFile`, `jdeSpecOpenCentralIndexed`, `jdeSpecSelectKeyed`, `jdeSpecSelectAll`, `jdeSpecFetch`, `jdeSpecInsert`, `jdeSpecDelete`, `jdeSpecFreeData`, `jdeSpecCommitEREvent`, `jdeSpecClose`, `jdeSpecCloseRepository` | Spec records: save location staging, version records, local DD cache | Shipped headers (`specencapsapi.h`, `specencapstructures.h`) |

Spec result codes used: 8 duplicate key, 23 no entries, 24 no more entries, 26 passed, 29 locked, 30 record not
found (`specencapstructures.h`).

## Business functions

| Function | Data structure | Used for | Source |
|---|---|---|---|
| `GetAuditInfo` (B9800100) | `D9800100` | Signed-in user and machine key for audit columns | Shipped headers (`b9800100.h`) |
| `GetUID` (B9090002) | `D9000A` (`szTaskID`) | New task ids | Shipped headers (`b9090002.h`) |
| `RequestCheckOut` (N9860WA) | `D9860WF` | UDO token and checkout into the UDO project | Shipped headers (`<path code>\include64\n9860wa.h`) |

## Structures

| Structure | Source |
|---|---|
| `JDESPEC_DATA` (`SPECDATA`), spec type ids (`JDESPEC_TYPE`) | `specencapstructures.h` |
| Spec keys: name/version keys, `RDASPEC` key (report, version, record type, ids), `GBRLINK` key 1, `GBRSPEC` key 1 | `specencapstructures.h`, spec key layouts |
| `jdedbblob` (`BLOB`) | `JDETYPES.H` |
| `F98780R`, `KEY1_F98780R` (also used for F98780US) | `include64/f98780r.h` |
| `F983051`, `KEY1_F983051` | `include64/f983051.h` |
| `F9860`, `F9861`, `F9862` | `include64/f9860.h`, `f9861.h`, `f9862.h` |
| Rows and keys of F9200, F9202, F9203, F9210, F0004, F0005, F9000, F9001, F9006 and the custom tables | Read at run time from `<path code>\include64\<table>.h` (shipped or generated headers; natural alignment) |
| Local version spec record: 8-byte header, report and version names (22 bytes each, wide characters), record type at byte 52 | Customer's own local specs, read through the spec API |

## Tables

| Table | Used for | Source |
|---|---|---|
| F98220, F98221, F98222 | Projects, developers, project objects (OMWPOS1 token, OMWCHS checked out) | Oracle OMW documentation; customer's own data |
| F98230 | Save location of an environment (configured in the profile) | Oracle OMW documentation |
| F98780R | PAR of the last save in the save location | Shipped header `f98780r.h`; customer's own data |
| F98780US | User's import row for an OMW import | Shipped header `f98780r.h` layout; customer's own data |
| F98740 (EVSK, VERS, PRDTYP) | Event rule links in the save location | Oracle spec table documentation; customer's own data |
| F9860, F9861, F9862 | Object librarian | Oracle documentation; shipped headers |
| F983051 | Versions (VLISTMODE, DSTNM processing option template, PODATA processing option values: UTF-16 text `v1\|v2\|...\0 1\|<template>\|<ids>\0\0`) | Oracle documentation; shipped header; customer's own data |
| F9200, F9202, F9203, F9210 | Data dictionary items | Oracle data dictionary documentation; shipped headers |
| F0004, F0005 | UDC types and values | Oracle documentation; shipped headers |
| F9000, F9001, F9005, F9006 | Tasks, relationships, role variants | Oracle Solution Explorer documentation; shipped headers |
| F9860W, F9861W | UDO header and records (WOSTATUS UDC H95/US, MODCMT target project) | Oracle UDO documentation; customer's own data |

## UDCs

| UDC | Used for | Source |
|---|---|---|
| H92/OT, H92/WT | OMW object types and UDO types in the naming convention | Customer's own UDC tables |
| H92/PT, H92/SV | Project type and severity of new projects (profile, default 02 / 11) | Customer's own UDC tables |
| H90/TT, 98/CD | Task types, option codes | Customer's own UDC tables |
| H95/US | UDO record status | Customer's own UDC tables |

## File formats

| Format | Source |
|---|---|
| Object PAR: zip with `specs.zip` (spec XML per record in folders per spec type), `F9860.xml`, `F9862.xml` (rows of `col name=...` elements), `source/`, `include/`, `source64/`, `include64/` | OMW export of the customer's own objects |
| Version specs zip: `RDASPEC/<report>.<version>.<type>.<ids>.xml`, `PODATA/<object>.<version>.json` | Same spec XML as an OMW export; PODATA member: product format (jdekit version builder) |
| Orchestrator Studio UDO names (F9860W WOOBNMS / WOBNM) | Customer's own data |
| Project naming convention `<BASE>_<NN>[N|V|U]` | Product rule (this package) |
