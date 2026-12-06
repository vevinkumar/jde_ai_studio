# Designing orchestrations

Guidance for an agent that designs Orchestrator Studio orchestrations, builds them with `jdekit.orch`, imports and
tests them with the runner's AIS tools. The definition format itself: `jdekit.orch.definition_help()`. Tools and
settings: [ais-orch.md](ais-orch.md).

## 1. Lifecycle

| # | Step | How |
|---|---|---|
| 1 | Design | Inputs, data sources, steps, outputs, security, open questions. Get the developer's answers before building. |
| 2 | Scope | The UDO project (`<BASE>_<NN>U`) and the UDO names, confirmed on a scope card (names may be patterns, e.g. `DEMO_*`) |
| 3 | Definition | JSON definition with the Groovy sources inline and `tests` cases (inputs and expected outputs) |
| 4 | Build and lint | `jdekit.orch.build(definition)`: refuses a definition that breaks the rules below; `lint` for zips built elsewhere |
| 5 | Import | `jde_orch_import` with `dry_run` first, then for real. Imports into the development Orchestrator Studio as the developer's personal objects and verifies every object and Groovy script |
| 6 | OMW names | New objects get the Studio's own OMW numbers: copy `renamed` into the definition |
| 7 | Test | `jde_orch_run` for each test case (`expect`), then the developer tests in the Studio (Refresh Cache first after a re-import) |
| 8 | UDO project | `jde_omw_udo_move` into the `_U` project, **before** Request Publish |
| 9 | Publish | Manual: Request Publish in the Studio, approval in the UDO administration (P98220U), promotion, UDO security for the roles |

UDO status values (UDC H95/US) the developer will see: 01 Personal, 02 Editing (reserved), 03 Pending Review,
04 Reviewing, 05 Pending Approval, 06 Approved, 07 Pending Promote, 08 Shared, 25 Rework. An approval shares the
UDO in the OMW project recorded on the user's record: on import that is the personal project, so move the UDOs into
the UDO project before requesting publish; otherwise they are shared in the personal project and need a second
reserve and publish round.

Objects that exist only as shared (published) records are not imported: reserve them into the UDO project first.
Objects that are the developer's own records are replaced only with `overwrite`.

## 2. Step types

| Type | What it does | Output |
|---|---|---|
| Groovy custom request | Validates inputs, prepares filter values, shapes the response | Named scalars and one array (JSON text) |
| Data request (BROWSE / AGGREGATION) | Reads a table or business view with conditions; aggregations with SUM, COUNT, COUNT_DISTINCT, MIN, MAX, AVG and group-by | Raw output, read by a later Groovy step |
| Form request | Runs one application form: field and QBE values, buttons, returned controls | Raw output (grid rows keyed `z_<ALIAS>_<id>`) |
| Business function call | Calls a BSFN with its data structure members | Named return variables |
| Report | Launches a fixed UBE version (data selection and processing options from the version) | Raw output |
| Rule | Condition with true and false branches of steps | none |
| Child orchestration | Calls an existing orchestration | Its outputs |

Use a data request for totals, counts, group-by, IN-lists and large row sets; a form request for bounded lists
with ready-made descriptions and the application's own security.

## 3. Hard rules

* **No orchestration-level output manipulation.** Clients that discover orchestrations (such as MCP servers) build
  the response schema from the outputs mapped from steps. Filtering, sorting, totals and reshaping go in a Groovy
  step whose outputs (scalars plus one array) are mapped as the orchestration's outputs.
* **Orchestration version** `v3` on Tools 9.2.x; another version makes the Studio ask to override on import.
* **One variable namespace.** An output never repeats an orchestration input or an earlier output. Name pre-step
  results `Level_Used`, `Scope_Name`, `Q_From_Name`.
* **LIST conditions** (an IN-list fed by an array of an earlier Groovy step):
  * the data request needs the transformation to the LIST column variable (build adds it);
  * Include Empty Query Values must be on, and no other condition of that request may be blank (build sets and
    checks this). Make optional filters always-filled ranges (`0..99999999`) or filter in Groovy;
  * never let the array be empty: put one impossible value in it (`"~~"`);
  * the LIST column variable name is reserved: name inputs differently (`Search_Type` vs. column `AT1`).
* **Requests without a LIST** may keep Include Empty Query Values off: a blank EQUAL then means no filter.
* **Route with impossible keys, not with rules.** Keep a tool orchestration a straight line: every request runs,
  and the pre-step gives the unneeded ones an impossible key (date `01/01/1900`, range `0..0`), so they return
  nothing at once and discovery sees one fixed set of outputs. Use rules when a step must not run (writes, reports).
* **Bad input returns a plain `ErrorMessage`, never an exception.** The pre-step returns `Validation_Error` and
  impossible keys; the shaping step passes it out with empty results.
* **Studio cache.** After a re-import, Refresh Cache in the Studio before testing; a stale cache shows phantom
  mapping errors and can keep serving the old version. If nobody can refresh it, import changed objects under
  new names.

## 4. Groovy

* Signature: `HashMap<String, Object> main(OrchestrationAttributes orchAttr, HashMap inputMap)`. Log with
  `orchAttr.writeDebug(...)`.
* The Studio runs Groovy 2.4: no newer syntax; `new BigDecimal(x).intValue()` rather than chained `as` casts.
* Return every output as a String; return the array as JSON text (`new JsonBuilder(rows).toString()`).
* Keep the style plain: `if`/`else`, `+` concatenation, typed locals, one-line `//` comments. The Studio may refuse
  to save a valid script with an Elvis operator, ternaries inside GStrings, map addition, a long `/* */` header or a
  self-recursive closure. Walk nested raw outputs with an explicit stack (a `while` loop).
* Keep each script under about 22,000 characters (as escaped in the XML); over 24,575 the Studio may silently keep
  its default script. `jde_orch_import` reads every script back and reports `MISSING` when one did not arrive.
* Symptom of a step without its script or output mappings: the response holds `ServiceRequest1` ...
  `ServiceRequestN` raw outputs instead of the mapped outputs.
* Raw outputs vary: column keys as `F0101_AN8`, `F0101.AN8` or with `_desc`; normalise them to the alias. Cell
  values may be `{value, internalValue}`. Dates arrive as `MM/dd/yyyy`, `yyyyMMdd`, `yyyy-MM-dd` or epoch
  milliseconds; use `Calendar` for date arithmetic. Trim right-justified keys (business units) before comparing.
* Read inputs with a helper that treats null, `"null"` and blanks alike.

## 5. Form and data requests

* Form request tools: Groovy pre-step (validation, QBE values), the form request (raw output, `max_rows`, grid
  columns by control ID), Groovy shaping step (`Truncated` from `summary.moreRecords`). Mind the form's own default
  filters (set them explicitly, e.g. `"=*"`). A QBE cell holds one condition. Bypass Form Processing skips initial
  events such as Find on Entry, not the Find button's security.
* Data request tools: identity or security steps, a pre-step, BROWSE or AGGREGATION requests (raw output on), a
  shaping step that re-checks security. Business views use `targetType` `view` and columns `F4211.MCU`; `_desc`
  columns return value and description. Check how many rows a view's joins drop.
* Aggregation output: `{"groupBy": {"F0101.AT1": "C"}, "F0101.AN8_COUNT": 12}`: flatten `groupBy` into the row and
  strip the table prefix and the aggregation suffix. Group by codes for large group-bys and fetch names in small
  separate requests (names double the payload).
* Set row caps explicitly; count before capping, sort so the most useful rows survive, then set `Truncated` and a
  `Note` ("first 100 of 305 rows").

## 6. Orchestrations as tools for an agent

* Inputs: what (`Scope`, `Scope_ID`), how to split (`Breakdown`, `Rank_By`), when (`End_Date` default today,
  optional `Start_Date`), then filters (`Top_N`). Prefer defaults to required inputs; every invalid combination
  returns an `ErrorMessage` naming the valid shapes.
* Outputs: summary fields plus one array; names next to IDs; dates `MM/DD/YYYY`; amounts with two decimals as text;
  `ErrorMessage`, `Truncated`, `Note`, `Rows_Returned`; a fixed row cap (about 100 rows).
* `Note` explains anything that changes the meaning: partial periods, rows left out, partial totals, estimates.
* Description: what it returns, how to pick each input, defaults, limits, what it cannot do and which tool to use
  instead, two or three worked examples in words (some clients drop angle brackets).
* Build a new orchestration for a different output shape instead of overloading one already in use.

## 7. Naming

* UDO names: `<PREFIX>_<KIND>_<Name>` with letters, digits and `_` (max 50), e.g. `DEMO_ORCH_GetAddressNames`,
  `DEMO_GRVY_PrepAddressNames`, `DEMO_DREQ_AddressNames`, `DEMO_FREQ_WorkWithAddresses`, `DEMO_BSFN_GetParent`,
  `DEMO_RULE_HasAddress`, `DEMO_RPT_LaunchDemo`. The prefix is the site's convention for custom UDOs.
* OMW names: `ORC_` (orchestration), `SRE_` (service request), `RUL_` (rule), then 10 digits (`YYMMDD` + sequence)
  and a suffix. The Studio assigns them to new objects; keep the assigned names in the definition from then on.
  Publishing may rename objects again: build updates from the latest export of the published objects.
* Projects: the UDO project of the work, `<BASE>_<NN>U` (e.g. `PRJ100_01U`).

## 8. Updating published objects

* Build every update from the latest export of the published orchestration and its steps; copy the Studio's
  rewrites (for example `returnControlIDs` gaining `_desc`) back into the definition.
* Some rewrites change nothing (dropped `maxPageSize` on aggregations, added `<monitorEnvironments/>`).
* An import onto a shared object fails: reserve it into the UDO project first (`jde_omw_udo_move`), then import.
* After any manual change in the Studio, export again and compare with the build output (ignore `updateTime`).

## 9. Testing

* Every definition carries `tests` cases; run them with `jde_orch_run` (`expect`, `status`). Keep inputs of
  orchestrations that write (form requests, business functions, reports) on test records.
* Compute expected figures independently (table reads with `jde_query`), never from the Groovy logic.
* Replay a captured raw output through the shaping logic: if the result is right, the problem is the step setup.
* Include error cases (bad input returns `ErrorMessage`), a large-scope case for payload size and the row cap, and
  cross-checks between tools and groupings.
