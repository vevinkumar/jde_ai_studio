"""The orchestration definition format, as text for an agent."""
from __future__ import annotations

HELP = r"""Orchestration definition (JSON object) -> Orchestrator Studio import zip (jdekit.orch.build).

TOP LEVEL
  name            UDO name of the orchestration: letters, digits, _ (max 50), e.g. DEMO_ORCH_GetAddressNames
  short           description shown in the Studio and to agents that discover the orchestration
  omw             optional OMW name ORC_<10 digits><suffix>. Leave it out for a new orchestration: build assigns a
                  placeholder and the Studio gives every new object its own number on the first import. After the
                  first import put the Studio's names (jde_orch_import result "renamed") into the definition.
  omw_suffix      suffix of placeholder OMW names (default CUST)
  product_code    two-digit system code (default 55)
  version         orchestration version (default v3, the version Tools 9.2.x imports without asking)
  inputs          ["Name", {"name": "Max_Rows", "type": "String", "required": false}, ...]
  steps           list of steps, run in order (see STEP TYPES)
  tests           optional cases for jde_orch_run: [{"name", "in": {input: value},
                  "expect": {output: value | "~regex" | {"count": n} | {"min_count": n}}, "status": "SUCCESS"}]

EVERY STEP
  type            groovy | data | bsfn | form | report | rule | orchestration | existing
  name            UDO name of the service request / rule / child orchestration (unique in the definition)
  omw             optional for new objects (SRE_... for service requests, RUL_... for rules); required for an
                  'orchestration' step and for an 'existing' step that is not built in this definition
  in              {target: source}. Source = an orchestration input, an earlier step output, "User Id",
                  "<step>.output" (raw output of an earlier data/form/bsfn/report/orchestration/existing step;
                  turns that step's raw output on), or "=literal"
  out             step outputs (groovy: the keys the script returns; orchestration/existing: outputs used later)
  iterate         optional: name of an array returned by an earlier groovy step; the step runs once per row and
                  the array's columns are valid sources in 'in'
  map             true on the groovy step whose outputs (out + array) are the orchestration's response
                  (default: the last top-level groovy step). Only a groovy step can be mapped.

STEP TYPES
  groovy          custom request. short, script (Groovy source text with
                  "HashMap<String, Object> main(OrchestrationAttributes orchAttr, HashMap inputMap)"),
                  in {input: source}, defaults {input: value}, out [names], array {"name", "columns": [...]}
                  (one array output, returned by the script as JSON text)
  data            data request. short, table (F... table or V... business view), service BROWSE | AGGREGATION,
                  max_rows (1000), include_empty (false), return ["F0101.AN8", ...],
                  where [[column, operator, values]] with operators EQUAL, NOT_EQUAL, BETWEEN (two values),
                  LESS_EQUAL, GREATER_EQUAL (one value) and LIST ([column, "LIST", {"array", "column"}] fed by an
                  earlier groovy array). Values are literals or ${Var}; every ${Var} needs "in": {"${Var}": source}.
                  aggregation (AGGREGATION only): {"sum": [cols], "agg": [[col, COUNT|COUNT_DISTINCT|MIN|MAX|AVG|SUM]],
                  "group": [col | [col, true for the description]], "order": [col | {column, aggregation, direction}]}.
                  No named outputs: read "<step>.output" in a later groovy step.
  bsfn            business function call. short, object (B0100002), function, dstr (D0100381),
                  members {member: [controlId, "String" | "Numeric" | "Date - yyyyMMdd"]} (all data structure
                  members), in {member: source}, returns {variable: member} (the step outputs)
  form            form request on one form. short, form (P01012_W01012B), version ("" = default), title,
                  fields {"54": variable | [variable, SetControlValue|SetQBEValue|SetComboByValue], "1[19]": ...}
                  (header control IDs, grid QBE columns as grid[column]), in {variable: source},
                  actions [["15", "Find"]] (buttons pressed in order), return {"header": [ids], "grid": [column
                  ids], "grid_id": 1}, max_rows (100), bypass_er (true). No named outputs: read "<step>.output"
                  in a later groovy step (grid rows are keyed z_<ALIAS>_<controlId>).
  report          UBE launch of a fixed version. short, report, version, queue, fire_and_forget (true),
                  version_variable (its only input), jde_log, jde_debug_log, logging_level (0-6)
  rule            condition with branches. short, match all | any, when [[variable, "=" | "!=" | ">", value
                  (, String | Numeric)]] ("" = blank), in (must feed every tested variable), then [steps],
                  else [steps] (at least one non-empty; nested rules allowed)
  orchestration   a child orchestration that already exists in the target environment (omw required);
                  out = its outputs used by later steps
  existing        a service request that already exists (omw and sub_type DATA_REQUEST | CUSTOM | FORM_REQUEST |
                  CONNECTOR | REPORT required), or the name of a service request built earlier in this definition
                  to call it again

RULES BUILD ENFORCES
  * one variable namespace: an output never repeats an input or an earlier output
  * every ${Var} of a data step is fed by 'in', and every fed ${Var} is used
  * LIST conditions get their column transformation and Include Empty Query Values automatically; a request with a
    LIST cannot have blank values
  * no orchestration-level output script: the response comes from the mapped groovy step
  * Groovy scripts stay under 24,575 characters as written in the XML

EXAMPLE
  {"name": "DEMO_ORCH_GetAddressNames", "short": "Address book names by search type",
   "inputs": ["Search_Type", "From_Name"],
   "steps": [
    {"type": "groovy", "name": "DEMO_GRVY_PrepAddressNames", "short": "Validate the inputs",
     "script": "...", "in": {"Search_Type": "Search_Type", "From_Name": "From_Name"},
     "out": ["Validation_Error", "Q_From_Name"], "array": {"name": "Types", "columns": ["AT1"]}},
    {"type": "data", "name": "DEMO_DREQ_AddressNames", "short": "F0101 names", "table": "F0101",
     "max_rows": 200, "in": {"${From}": "Q_From_Name"},
     "where": [["F0101.AT1", "LIST", {"array": "Types", "column": "AT1"}],
               ["F0101.ALPH", "GREATER_EQUAL", ["${From}"]]],
     "return": ["F0101.AN8", "F0101.ALPH", "F0101.AT1"]},
    {"type": "groovy", "name": "DEMO_GRVY_ShapeAddressNames", "short": "Shape the response", "script": "...",
     "in": {"Raw": "DEMO_DREQ_AddressNames.output", "Validation_Error": "Validation_Error"},
     "out": ["ErrorMessage", "Rows_Returned", "Truncated"],
     "array": {"name": "Rows", "columns": ["Address_Number", "Name", "Search_Type"]}, "map": true}]}
"""


def definition_help() -> str:
    return HELP
