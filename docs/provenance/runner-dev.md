# Provenance: runner development tools (dev_read, run)

External functions, structures, tables and file formats used by `runner/src/jde_runner/features/dev_read.py`,
`features/run.py` and the kernel helpers `kernel/dev_tables.py`, `kernel/specs_export.py`, `kernel/bsfn.py`,
`kernel/ube.py` and `kernel/logs.py`. Interfaces already listed in the top-level `PROVENANCE.md` (session attach,
table reads, `DBREF`, `SELECTSTRUCT`, `JDEDATE`, `MATH_NUMERIC`, `TABLECACHE`) are reused as listed there.

## Kernel functions (`jdekrnl.dll`, `jdel.dll`)

| Function | Used for | Source |
|---|---|---|
| `JDB_OpenTable` with an index id, `JDB_FetchKeyed` | Version row of F983051 by index 1 (PID, VERS) | JDB API reference |
| `JDB_SetSelection`, `JDB_SelectKeyed`, `JDB_Fetch`, `JDB_GetTableColValue`, `JDBRS_GetTableSpecsFromHandle` | Spec table rows including BLOB columns, in a named data source | JDB API reference; shipped headers (`JDEKSTRT.H`) |
| `jdeUTime_FormatUTCSpecString` | UTime column of F98780R | Shipped headers |
| `ParseNumericString` | Numeric selection values and business function inputs | Math numeric API reference |
| `jdeGetUsersEnvironmentName`, `jdeGetEnvironmentPathCode` | Signed-in environment and its path code (default central objects data source) | Shipped headers |
| `jdeGetHostName` | Machine key of a local report run | Shipped headers |
| `JDBRS_GetDSTMPLSpecs` | Data structure template members (business functions, processing option templates) | Shipped headers (`JDEKSTRT.H`) |
| `jdeCreateBusinessFunctionParms`, `jdeCallObject`, `jdeFreeBusinessFunctionParms` | Business function call without a form | Business function API reference; shipped headers |
| `jdeListGetFirstEx`, `jdeListGetNextEx` | Walk the error list collected by `jdeCallObject` | Shipped headers (`jdel.dll` list API) |
| `jdeCallocInternalV` (the `jdeAlloc` macro) | Allocate the `UBEVAR` that `jdeLaunchUBE` frees | Shipped headers (`jde.h` memory macros) |
| `JDB_SetKernelType` | Run the local report as the signed-in client's kernel type (`KERNEL_NET`), so database output sections run | Shipped headers (kernel type constants) |
| `jdeLaunchUBE` | Run a report version on this client (`szHostName` `LOCAL`, synchronous) | Shipped headers (`JDEKSTRT.H`) |

## Structures

| Structure | Source |
|---|---|
| `jdedbblob` (`JDEDBBLOB`, `BLOB`) | `JDETYPES.H` (native alignment, `jdesize_t` = 32-bit) |
| `DSTMPL`, its header and detail records (`DSHDR`, `DSDTL`) | Shipped headers (`JDEKSTRT.H`), 64-bit natural alignment |
| `tagSERVER_ERROR`, `tagSERVER_ERROR_LIST` | `JDEKSTRT.H` |
| `BHVRCOM.lpError` (offset 208 in the 64-bit layout) | Shipped headers (`BHVRCOM`); the offset is the member's position in the 64-bit natural-alignment layout |
| `tagUBEVAR` | `JDEKSTRT.H` |
| `F983051` row and its index 1 key | `<pathcode>\include64\f983051.h` |
| Business function data structures `tagDS<template>` | The function's own header (`<pathcode>\include\<member>.h`, `include64`), kernel headers in `system\include` (`JDEKSTRT.H`), or the checked-in PAR's `include/` files |
| C scalar types `JCHAR`, `MATH_NUMERIC`, `JDEDATE`, `ID`, `BOOL` | `JDETYPES.H`, `jde.h` |

## Tables read

| Table | Purpose |
|---|---|
| F9862 | Business function: member, description, data structure, NER event key |
| F9210 | Data item type, size and decimals of members and processing options |
| F9203 | Error message titles of business function errors |
| F9860 | Object type (FUNO) for spec export |
| F983051 | Versions, PO template and saved processing option values (`PODATA`) |
| F98761, F98760 | Report specs and texts (central objects); version data selection records (`RDASelect`) |
| F98751, F98750, F98752, F98753 | Application specs, texts and server records (central objects) |
| F98710, F98711, F98712, F98713 | Table specs (central objects) |
| F98720 | Business view specs (central objects) |
| F98762 | Business function specs (central objects) |
| F98743, F98306 | Data structure templates and processing option texts (central objects) |
| F98740, F98741 | Event rule links and event rules (central objects) |
| F98780R | OMW repository: the PAR of the last check-in of an object (central objects) |
| F986110 | Batch server job status (data source from the profile, `ube.batch_datasource`) |

All of these are the customer's own system tables, read through the JDB API in the data sources the local policy
allows.

## File formats

| Format | Used for | Source |
|---|---|---|
| PAR (zip with `specs.zip`, `manifest.xml`, source folders) | Spec export and checked-in PAR | The customer's own OMW exports and repository rows |
| Spec XML (RDA, FDA, ER, data structure, business view), raw deflate in BLOB columns | Written as stored | The customer's own central objects; deflate per RFC 1951 (Python `zlib`) |
| `PODATA` text (`values \0 format|template|ids \0\0`, UTF-16) | Processing option values | The customer's own F983051 rows |
| `jde.ini` `[DEBUG]` and `[UBE]` keys | Log settings (read-only) | Oracle documentation (client `jde.ini` settings) |
| `jde.log`, `jdedebug.log`, UBE log line formats | Log entries | The customer's own client log files |
| Print queue file names (`<report>_<version>_D<yymmdd>_T<time>.<ext>`, `<report>_<version>_<job>_<type>.<ext>`) | Local runs and their outputs | The customer's own print queue folder |
| Zip (PKWARE APPNOTE) | PAR reading and writing | PKWARE APPNOTE, Python `zipfile` |
| Base64 (RFC 4648), SHA-256 (FIPS 180-4) | Binary results | IETF RFC 4648, NIST FIPS 180-4 |
