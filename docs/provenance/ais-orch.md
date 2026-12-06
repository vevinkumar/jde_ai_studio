# Provenance: AIS tools and orchestrations (ais-orch)

External services, functions and formats used by `runner/src/jde_runner/features/ais.py`,
`runner/src/jde_runner/ais/` and `jdekit/src/jdekit/orch/`. No kernel function is used.

## AIS REST services (documented)

Source: Oracle, *JD Edwards EnterpriseOne Tools REST API for the AIS Server* (docs.oracle.com, cross-product 9.2
REST API reference) and the AIS Server Programmer's Guide.

| Service | Used for | Source |
|---|---|---|
| `GET /jderest/defaultconfig` (`aisVersion`, `defaultEnvironment`, `defaultJasServer`) | Reachability, release, the server's default environment for the write check | REST API reference, Default Config Service |
| `POST /jderest/v2/tokenrequest` (`username`, `password`, `environment`, `role`, `deviceName`; answer `userInfo.token`, `environment`, `username`, `userInfo.addressNumber`) | Sign-on for form requests and the check | REST API reference, Token Request Service |
| `POST /jderest/v2/tokenrequest/logout` (`token`) | Sign-off | REST API reference, Token Request Service |
| `POST /jderest/v2/formservice` (`formName`, `version`, `formActions` with `command` / `controlID` / `value` and `gridAction` (`gridID`, `gridRowUpdateEvents`, `gridRowInsertEvents`, `gridColumnEvents`), `returnControlIDs`, `maxPageSize`, `findOnEntry`, `formInputs`, `formServiceAction`, `outputType` `GRID_DATA`, `aliasNaming`; answer `fs_<form>` with `data`, `gridData` (`columns`, `rowset`, `summary`), `errors`, `warnings`, `sysErrors`, `currentApp`) | `jde_ais_form` | REST API reference, Form Service "Execute a Form v2"; AIS Server Programmer's Guide, form service calls |
| `SelectRow` control ID `<grid>.<row>` | Grid row selection in a form request | AIS Server Programmer's Guide, form service calls (available actions) |
| Headers `jde-AIS-Auth`, `jde-AIS-Auth-Device`; `ServiceErrorResponse` (`message`, `exception`) | Token header, device name, error text | REST API reference |
| Web environment names (`J` + environment, e.g. `JDV920`) | Mapping AIS environments to policy write environments | Customer's own AIS configuration (`defaultEnvironment` as the server reports it) |

## Orchestrator Studio services (Studio client calls)

These are the calls the Orchestrator Studio web client makes for its Import page, its object lists and its Run
Orchestration button. They are used exactly as the Studio client sends them, with the Studio's device name
`JDE__Studio`.

**Pending pre-release review** (listed in [PROVENANCE.md](../../PROVENANCE.md) with the other extended features):

* **Import** (`jde_orch_import`, with the read-back and the OMW name lookup): source is the request and answer
  shapes the Orchestrator Studio's own web page sends and receives, observed in the browser. They can change with a
  tools release. Fallback: the developer imports the zip that `jde_orch_build` produces on the Orchestrator
  Studio's Import page (a documented Studio feature); the Studio can still lint and inspect it.
* **Test run** (`jde_orch_run`): the Studio's Run Orchestration call, which runs the signed-in user's own
  (personal, unpublished) version. Fallback: the documented `/jderest/v3/orchestrator/<name>` service, which runs
  the orchestrations available to the signed-in user; whether it reaches a personal, unpublished UDO has to be
  checked on the customer's tools release. Otherwise the developer tests in the Orchestrator Studio.
* Both tools use the same sign-on as the Studio page (`/jderest/studio/login`). Turning them off: add
  `orch_import` and `orch_run` to the policy's `refused_actions`.

| Service | Used for | Source |
|---|---|---|
| `POST /jderest/studio/login`, `/jderest/studio/logout` | Studio sign-on and sign-off | Orchestrator Studio client calls |
| `POST /jderest/studio/importexport/uploadFile/<file>/<id>/application-x-zip-compressed/true/1` (`metaData` = zip, base64; answer `fileList` with `message` `ready_to_submit` / `file_exists` / `only_shared_records` / `no_update_allowed`) | Upload and import plan | Orchestrator Studio client calls |
| `POST /jderest/studio/importexport/saveUploadedFile/<id>` (`metaData` = selection JSON, `user` = address number) | Import the selected objects; an empty selection cleans up the upload | Orchestrator Studio client calls |
| `POST /jderest/studio/udo/getList/<ORCH\|SREQ\|RULE>` (`name`, `omwObjectName`, `group`) | OMW names the Studio gave imported objects | Orchestrator Studio client calls |
| `POST /jderest/studio/udo/getSingle/<type>/<OMW name>` (`metaData`) | Read back an imported object, Groovy check | Orchestrator Studio client calls |
| `POST /jderest/studio/client/orchestrator/<name>` (inputs as a flat JSON object; answer outputs plus `jde__status`, `jde__serverExecutionSeconds`) | `jde_orch_run` | Orchestrator Studio client calls; response fields as in the documented `/jderest/v3/orchestrator/<name>` service |

## File formats

| Format | Used for | Source |
|---|---|---|
| Orchestrator Studio import/export zip: `Orchestrations/`, `ServiceRequests/`, `Rules/` folders with one XML document per UDO (`Orchestration`, `ServiceRequest`, `Rule` roots; steps, transformations, output mappings, data request conditions and aggregations, form actions, BSFN inputs and return controls, UBE launch, rule conditions) | `jdekit.orch` build, lint, inspect; runner import check | Customer's own Orchestrator Studio exports (Tools 9.2.x); Oracle Orchestrator Studio guide for the object types and their settings |
| Data request condition operator codes (EQUAL 0, NOT_EQUAL 1, BETWEEN 11, LIST 12, LESS_EQUAL 16, GREATER_EQUAL 18) | Data request XML | Customer's own Orchestrator Studio exports |
| Groovy custom request entry point `HashMap<String, Object> main(OrchestrationAttributes orchAttr, HashMap inputMap)` | Definition check | Oracle Orchestrator Studio guide (custom service requests); Studio's default script |
| ZIP (PKWARE APPNOTE) | Import zips | Python `zipfile` |

## Windows

| Function / structure | Used for | Source |
|---|---|---|
| `CredWriteW`, `CredReadW`, `CredFree` (`advapi32.dll`) | Store and read the AIS password | Microsoft Win32 documentation (wincred.h) |
| `CREDENTIALW`, `CRED_TYPE_GENERIC` (1), `CRED_PERSIST_LOCAL_MACHINE` (2), `CRED_MAX_CREDENTIAL_BLOB_SIZE` (5 * 512), `ERROR_NOT_FOUND` (1168) | Credential layout and constants | Microsoft Win32 documentation (wincred.h, winerror.h) |

## Protocols

| Interface | Used for | Source |
|---|---|---|
| HTTP/1.1, TLS (Python `urllib`, `ssl`), cookies (Python `http.cookiejar`) | AIS calls; the AIS session cookie | IETF RFC 9110, RFC 8446, RFC 6265 |
| JSON | Request and answer bodies | IETF RFC 8259 |
