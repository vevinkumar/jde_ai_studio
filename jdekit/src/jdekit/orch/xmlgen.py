"""XML of the objects in an Orchestrator Studio import zip, in the shape the Studio exports (Tools 9.2.x).

Every function takes a checked definition or step (see definition.py) and returns one XML document as text.
"""
from __future__ import annotations

import textwrap

from .reader import OPERATORS

OPS = {v: k for k, v in OPERATORS.items()}       # operator name -> condition code
STEP_TAIL = """      <continueOnError>false</continueOnError>
      <additionalErrorText></additionalErrorText>
      <exceptionProcess></exceptionProcess>
      <exceptionProcessName></exceptionProcessName>
      <exceptionProcessType>NONE</exceptionProcessType>
      <exProcFireAndForget>false</exProcFireAndForget>
      <excInputs/>
      <includeRawOutput>{raw}</includeRawOutput>
      <fireAndForget>false</fireAndForget>
"""
SR_END = "    </serviceRequestSteps>\n  </serviceRequestSteps>\n</ServiceRequest>\n"


def esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def groovy_xml(code: str) -> str:
    """Groovy source as the Studio writes it: only & and < are escaped."""
    return code.replace("&", "&amp;").replace("<", "&lt;")


def _flag(value) -> str:
    return "true" if value else "false"


def _header(kind: str, d: dict) -> str:
    return (f"<?xml version='1.0' encoding='UTF-8'?>\n<{kind}>\n  <omwObjectName>{d['omw']}</omwObjectName>\n"
            f"  <studioVersion>{esc(d['studio_version'])}</studioVersion>\n  <name>{d['name']}</name>\n"
            f"  <shortDesc>{esc(d['short'])}</shortDesc>\n")


def _sr_header(d: dict, now: str, app_stack: bool = False) -> str:
    flag = _flag(app_stack)
    return (_header("ServiceRequest", d) + f"  <productCode>{esc(d['product_code'])}</productCode>\n"
            f"  <locale>en</locale>\n  <updateTime>{now}</updateTime>\n  <description></description>\n"
            f"  <group>0</group>\n  <appStack>{flag}</appStack>\n  <returnFromAllForms>{flag}</returnFromAllForms>\n"
            "  <bypassER>false</bypassER>\n  <serviceRequestSteps>\n")


def _outs(tag: str, names) -> str:
    return "".join(f'        <{tag} variableName="{esc(n)}" headerColumn="false">\n          <output>{esc(n)}</output>\n'
                   f"        </{tag}>\n" for n in names)


def groovy_sr(s: dict, now: str) -> str:
    """Custom service request with a Groovy script."""
    attrs = "".join(f'        <attributesToSet name="{esc(n)}">\n          <input>{esc(n)}</input>\n'
                    f"          <defaultValue>\n            <value>{esc(s['defaults'].get(n, ''))}</value>\n"
                    "          </defaultValue>\n        </attributesToSet>\n" for n in s["in"])
    arr = s.get("array")
    outs = s["out"] + ([arr["name"]] if arr else [])
    return (_sr_header(s, now) + '    <serviceRequestSteps type="customServiceRequest">\n'
            + ("      <attributesToSet>\n" + attrs + "      </attributesToSet>\n" if attrs else
               "      <attributesToSet/>\n")
            + "      <scriptLanguage>groovy</scriptLanguage>\n"
            f"      <groovyMethod>{groovy_xml(s['script'])}</groovyMethod>\n"
            + ("      <outputs>\n" + _outs("outputs", outs) + "      </outputs>\n" if outs else "      <outputs/>\n")
            + (f"      <array>{esc(arr['name'])}</array>\n      <arrayOutputs>\n" + _outs("arrayOutputs", arr["columns"])
               + "      </arrayOutputs>\n" if arr else "      <array></array>\n      <arrayOutputs/>\n")
            + "      <isAsynch>false</isAsynch>\n      <csvHasHeaders>false</csvHasHeaders>\n"
            "    </serviceRequestSteps>\n  </serviceRequestSteps>\n</ServiceRequest>\n")


def _condition(c) -> str:
    col, op, vals = c
    if op == "LIST":
        return (f"                  <condition>\n                    <controlId>{col}</controlId>\n"
                f"                    <operator>{OPS[op]}</operator>\n"
                "                    <operatorString>LIST</operatorString>\n"
                f"                    <arrayName>{esc(vals['array'])}</arrayName>\n"
                f"                    <columnName>{esc(vals['column'])}</columnName>\n                  </condition>\n")
    values = "".join(f"                      <value>\n                        <content>{esc(v)}</content>\n"
                     "                        <specialValueId>0</specialValueId>\n"
                     "                        <specialValueString>LITERAL</specialValueString>\n"
                     "                      </value>\n" for v in vals)
    return (f"                  <condition>\n                    <value>\n{values}                    </value>\n"
            f"                    <controlId>{col}</controlId>\n                    <operator>{OPS[op]}</operator>\n"
            f"                    <operatorString>{op}</operatorString>\n                  </condition>\n")


def _aggregation(a: dict) -> str:
    pairs = [(c, "SUM") for c in a.get("sum", [])] + [tuple(p) for p in a.get("agg", [])]
    aggs = "".join(f"            <aggregations>\n              <column>{c}</column>\n"
                   f"              <aggregation>{f}</aggregation>\n"
                   "              <specialHandling></specialHandling>\n            </aggregations>\n" for c, f in pairs)
    groups = "".join(f"            <groupBy>\n              <column>{g['column']}</column>\n"
                     f"              <specialHandling>{'USER' if g['description'] else ''}</specialHandling>\n"
                     f"              <description>{_flag(g['description'])}</description>\n"
                     "            </groupBy>\n" for g in a["group"])
    order = "".join(f"            <orderBy>\n              <column>{o['column']}</column>\n"
                    f"              <aggregation>{o.get('aggregation', 'SUM')}</aggregation>\n"
                    f"              <direction>{o.get('direction', 'DESC')}</direction>\n"
                    "              <specialHandling></specialHandling>\n            </orderBy>\n" for o in a["order"])
    return ("        <aggregation>\n          <aggregations>\n" + aggs + "          </aggregations>\n"
            "          <groupBy>\n" + groups + "          </groupBy>\n"
            + ("          <orderBy>\n" + order + "          </orderBy>\n" if order else "          <orderBy/>\n")
            + "          <currency/>\n        </aggregation>\n")


def _variable_names(columns) -> str:
    """'F0101.AN8' -> 'AN8 [F0101]', joined by |."""
    return "|".join(f"{c.split('.')[1]} [{c.split('.')[0]}]" for c in columns)


def data_sr(s: dict, now: str) -> str:
    """Data request (BROWSE or AGGREGATION) on a table or business view."""
    agg = s["service"] == "AGGREGATION"
    ret = s.get("return", [])
    conds = "".join(_condition(c) for c in s["where"])
    query = ("          <complexQuery>\n            <complexQuery>\n              <query>\n                <condition>\n"
             + conds + "                </condition>\n                <matchType>0</matchType>\n              </query>\n"
             "            </complexQuery>\n          </complexQuery>\n" if conds else "")
    return (_sr_header(s, now) + '    <serviceRequestSteps type="dataRequest">\n      <dataRequest>\n'
            "        <outputType>GRID_DATA</outputType>\n        <aliasNaming>true</aliasNaming>\n"
            "        <showActionControls>false</showActionControls>\n        <includeTimings>false</includeTimings>\n"
            "        <allowCache>false</allowCache>\n        <forceUpdate>false</forceUpdate>\n"
            "        <cacheTime>0</cacheTime>\n        <setDirtyOnly>false</setDirtyOnly>\n"
            "        <userPreferenceDateTimeFormat>false</userPreferenceDateTimeFormat>\n"
            "        <enableNextPageProcessing>false</enableNextPageProcessing>\n"
            f"        <maxPageSize>{s['max_rows']}</maxPageSize>\n"
            f"        <returnControlIDs>{'|'.join(ret)}</returnControlIDs>\n"
            f"        <variableNames>{esc(_variable_names(ret))}</variableNames>\n"
            "        <formActions/>\n        <query>\n" + query
            + "          <autoFind>true</autoFind>\n          <autoClear>true</autoClear>\n        </query>\n"
            "        <batchDataRequest>false</batchDataRequest>\n"
            f"        <targetName>{s['table']}</targetName>\n        <targetType>{s['target_type']}</targetType>\n"
            f"        <dataServiceType>{s['service']}</dataServiceType>\n"
            + (_aggregation(s["aggregation"]) if agg else "")
            + "        <monitorService>false</monitorService>\n"
            f"        <pageSize>{0 if agg else s['max_rows']}</pageSize>\n        <includeCount>false</includeCount>\n"
            f"        <includeEmptyQueryValues>{_flag(s['include_empty'])}</includeEmptyQueryValues>\n"
            "      </dataRequest>\n    </serviceRequestSteps>\n  </serviceRequestSteps>\n</ServiceRequest>\n")


def bsfn_sr(s: dict, now: str) -> str:
    """Business function call: a custom service request of the BSFN kind. Like the Studio, every data structure
    member that is not only returned is sent as an input (unfed ones blank)."""
    mem = s["members"]
    returned = set(s["returns"].values())
    ins = "".join(f"        <bsfnInputs>\n          <name>{esc(m)}</name>\n          <input>{esc(m)}</input>\n"
                  f"          <defaultValue></defaultValue>\n          <controlID>{mem[m][0]}</controlID>\n"
                  f"          <type>{esc(mem[m][1])}</type>\n        </bsfnInputs>\n"
                  for m in mem if m in s["in"] or m not in returned)
    rets = "".join(f"        <bsfnReturnControls>\n          <controlID>{mem[m][0]}</controlID>\n"
                   f"          <variable>{esc(v)}</variable>\n          <title>{esc(m)}</title>\n"
                   f"          <type>{'Date - yyyy-MM-dd' if mem[m][1].startswith('Date') else esc(mem[m][1])}</type>\n"
                   "        </bsfnReturnControls>\n" for v, m in s["returns"].items())
    return (_sr_header(s, now) + '    <serviceRequestSteps type="customServiceRequest">\n'
            "      <scriptLanguage>groovy</scriptLanguage>\n      <outputs/>\n"
            f"      <objectName>{s['object']}</objectName>\n      <functionName>{esc(s['function'])}</functionName>\n"
            f"      <dataStructureName>{s['dstr']}</dataStructureName>\n"
            + ("      <bsfnInputs>\n" + ins + "      </bsfnInputs>\n" if ins else "      <bsfnInputs/>\n")
            + ("      <bsfnReturnControls>\n" + rets + "      </bsfnReturnControls>\n" if rets else
               "      <bsfnReturnControls/>\n")
            + "      <isAsynch>false</isAsynch>\n      <csvHasHeaders>false</csvHasHeaders>\n" + SR_END)


def form_sr(s: dict, now: str) -> str:
    """Form request on one form (application stack on): set values, press buttons, return the listed controls."""
    acts = "".join(f'        <formActions type="input">\n          <input>{esc(v)}</input>\n'
                   f"          <mappedTo>{c}</mappedTo>\n          <action>{a}</action>\n"
                   f"          <title>{esc(v)}</title>\n        </formActions>\n" for c, v, a in s["fields"])
    acts += "".join(f'        <formActions type="action">\n          <controlID>{c}</controlID>\n'
                    f"          <action>DoAction</action>\n          <title>{esc(t)}</title>\n        </formActions>\n"
                    for c, t in s["actions"])
    acts += ('        <formActions type="action">\n          <controlID>return</controlID>\n'
             "          <title>Return Form Data</title>\n        </formActions>\n")
    return (_sr_header(s, now, app_stack=True)
            + f'    <serviceRequestSteps type="formRequest" appOID="{s["form"]}" bypassFormServiceEREvent="true">\n'
            f"      <formTitle>{esc(s['title'])}</formTitle>\n"
            + (f"      <version>{s['version']}</version>\n" if s["version"] else "")
            + "      <formActions>\n" + acts + "      </formActions>\n      <formInterconnects/>\n"
            f"      <returnControlIDs>{s['return_ids']}</returnControlIDs>\n"
            "      <returnValueHeaderNames></returnValueHeaderNames>\n      <stopOnWarning>false</stopOnWarning>\n"
            f"      <maxPageSize>{s['max_rows']}</maxPageSize>\n      <pageSize>{s['max_rows']}</pageSize>\n"
            "      <outputType>GRID_DATA</outputType>\n      <turboMode>Low</turboMode>\n"
            "      <excludeSummaryRow>false</excludeSummaryRow>\n      <enableAsyncEvents>false</enableAsyncEvents>\n"
            "      <queryObjectName>_AllRecords</queryObjectName>\n      <allowCache>false</allowCache>\n"
            "      <forceUpdate>false</forceUpdate>\n      <cacheTime>0</cacheTime>\n"
            f"      <bypassER>{_flag(s['bypass_er'])}</bypassER>\n" + SR_END)


def report_sr(s: dict, now: str) -> str:
    """Report (UBE) launch of a fixed version; data selection and processing options come from the version."""
    return (_sr_header(s, now) + '    <serviceRequestSteps type="batch">\n      <launchUBERequest>\n'
            f"        <reportName>{s['report']}</reportName>\n        <reportVersion>{s['version']}</reportVersion>\n"
            f"        <queueName>{esc(s['queue'])}</queueName>\n"
            f"        <fireAndForget>{_flag(s['fire_and_forget'])}</fireAndForget>\n"
            + ("        <jdeLog>true</jdeLog>\n" if s["jde_log"] else "")
            + ("        <jdeDebugLog>true</jdeDebugLog>\n" if s["jde_debug_log"] else "")
            + (f"        <reportLoggingLevel>{s['logging_level']}</reportLoggingLevel>\n" if s["logging_level"] else "")
            + (f"        <versionVariable>{esc(s['version_variable'])}</versionVariable>\n"
               if s["version_variable"] else "")
            + "      </launchUBERequest>\n      <executeOrDownload>execute</executeOrDownload>\n"
            "      <downloadImmediately>false</downloadImmediately>\n" + SR_END)


def rule_xml(s: dict, now: str) -> str:
    conds = ""
    for var, op, value, typ in s["when"]:
        blank = value == ""
        conds += (f'    <conditions operator="{esc(op)}" type="{typ}">\n      <value1>\n'
                  f"        <value>{esc(var)}</value>\n      </value1>\n"
                  f'      <value2 type="{"" if blank else typ}" literalValue="true">\n'
                  f"        <value>{'jde__blank' if blank else esc(value)}</value>\n      </value2>\n    </conditions>\n")
    match = "matchAll" if s["match"] == "all" else "matchAny"
    return (f"<?xml version='1.0' encoding='UTF-8'?>\n<Rule matchType=\"{match}\">\n"
            f"  <omwObjectName>{s['omw']}</omwObjectName>\n  <studioVersion>{esc(s['studio_version'])}</studioVersion>\n"
            f"  <name>{s['name']}</name>\n  <shortDesc>{esc(s['short'])}</shortDesc>\n"
            f"  <productCode>{esc(s['product_code'])}</productCode>\n  <locale>en</locale>\n"
            f"  <updateTime>{now}</updateTime>\n"
            "  <description></description>\n  <scriptLanguage>groovy</scriptLanguage>\n"
            "  <conditions>\n" + conds + "  </conditions>\n</Rule>\n")


def _transformation(target: str, source: str) -> str:
    if source.startswith("="):
        return f'        <transformations input="" output="{esc(target)}" defaultValue="{esc(source[1:])}"/>\n'
    return f'        <transformations input="{esc(source)}" output="{esc(target)}" defaultValue=""/>\n'


def _mappings(s: dict) -> str:
    scal = "".join("          <formOutputMappings>\n            <formIndex>0</formIndex>\n            <outputMappings>\n"
                   f"              <outputMappings>\n                <name>{esc(n)}</name>\n"
                   f"                <id>{esc(n)}</id>\n"
                   "                <type>String</type>\n              </outputMappings>\n            </outputMappings>\n"
                   "          </formOutputMappings>\n" for n in s["out"])
    arr = s.get("array")
    grid = ""
    if arr:
        cols = "".join(f"                  <outputMappings>\n                    <name>{esc(c)}</name>\n"
                       f"                    <id>{esc(c)}</id>\n                    <type>String</type>\n"
                       "                  </outputMappings>\n" for c in arr["columns"])
        grid = ("          <formOutputMappings>\n            <formIndex>0</formIndex>\n"
                f"            <name>{esc(arr['name'])}</name>\n            <outputToFile>false</outputToFile>\n"
                "            <outputType>CSV</outputType>\n            <csvDelimiter>,</csvDelimiter>\n"
                "            <keepTempFiles>false</keepTempFiles>\n            <overwriteFile>false</overwriteFile>\n"
                "            <removeRowsetFromResponse>false</removeRowsetFromResponse>\n"
                "            <gridOutputMappings>\n              <gridOutputMappings>\n                <outputMappings>\n"
                + cols + "                </outputMappings>\n              </gridOutputMappings>\n"
                "            </gridOutputMappings>\n          </formOutputMappings>\n")
    return ("      <outputMappings>\n        <formOutputMappings>\n" + scal + grid
            + "        </formOutputMappings>\n      </outputMappings>\n")


def _step(s: dict, d: dict, tag: str = "orchestrationSteps") -> str:
    """One orchestration step; a rule carries its true/false branches, nested one level deeper."""
    typ = {"rule": "Rule", "orchestration": "Orchestration"}.get(s["type"], "ServiceRequest")
    sub = f' subType="{s["sub_type"]}"' if typ == "ServiceRequest" else ""
    trs = "".join(_transformation(t, src) for t, src in s["in"].items())
    x = (f'    <{tag} type="{typ}"{sub} iterateOver="{esc(s.get("iterate") or "")}">\n'
         f"      <name>{s['name']}</name>\n      <omwObjectName>{s['omw']}</omwObjectName>\n"
         f"      <stepId>{s['step_id']}</stepId>\n"
         + ("      <transformations>\n" + trs + "      </transformations>\n" if trs else "      <transformations/>\n")
         + (_mappings(s) if s is d["map_step"] else "      <outputMappings/>\n"))
    if s["type"] == "rule":
        for branch, key in (("trueActions", "then"), ("falseActions", "else")):
            kids = "".join(textwrap.indent(_step(c, d, branch), "    ") for c in s[key])
            x += f"      <{branch}>\n{kids}      </{branch}>\n" if kids else f"      <{branch}/>\n"
    return x + STEP_TAIL.format(raw=_flag(s["raw"])) + f"    </{tag}>\n"


_ORCH_FLAGS = (
    "  <description></description>\n  <message></message>\n  <warningMessage></warningMessage>\n"
    "  <errorMessage></errorMessage>\n  <includeMessage>false</includeMessage>\n"
    "  <includeWarningMessage>true</includeWarningMessage>\n  <includeErrorMessage>true</includeErrorMessage>\n"
    "  <includeStatus>true</includeStatus>\n  <includeTimestamp>true</includeTimestamp>\n"
    "  <includeExecutionTime>true</includeExecutionTime>\n  <inputFormat>Generic</inputFormat>\n"
    "  <jobQueue>JDE__DEFAULT</jobQueue>\n  <scheduleUDOName></scheduleUDOName>\n  <scheduleName></scheduleName>\n"
    "  <stateful>false</stateful>\n  <statefulVersion>0</statefulVersion>\n"
    "  <publicStatefulVersion>0</publicStatefulVersion>\n  <requireStepId>false</requireStepId>\n"
    "  <monitorOnStart>false</monitorOnStart>\n  <monitorAllEnvironments>false</monitorAllEnvironments>\n"
    "  <monitorAllUsers>false</monitorAllUsers>\n  <monitorEnvironments/>\n  <monitorUsers/>\n"
    "  <nullDateAsString>false</nullDateAsString>\n  <isPrivate>false</isPrivate>\n"
    "  <exampleOutput></exampleOutput>\n  <scheduleInput>{}</scheduleInput>\n")


def orchestration_xml(d: dict, now: str) -> str:
    inputs = "".join(f'    <inputTypes type="{esc(i["type"])}" required="{_flag(i["required"])}" '
                     'useBlankDefault="false">\n'
                     f"      <name>{esc(i['name'])}</name>\n      <displayName>{esc(i['name'])}</displayName>\n"
                     "    </inputTypes>\n" for i in d["inputs"])
    steps = "".join(_step(s, d) for s in d["steps"])
    return (_header("Orchestration", d) + f"  <version>{esc(d['version'])}</version>\n"
            f"  <productCode>{esc(d['product_code'])}</productCode>\n  <locale>en</locale>\n"
            f"  <updateTime>{now}</updateTime>\n"
            + _ORCH_FLAGS + ("  <inputTypes>\n" + inputs + "  </inputTypes>\n" if inputs else "  <inputTypes/>\n")
            + "  <variableTypes/>\n  <orchestrationSteps>\n" + steps + "  </orchestrationSteps>\n</Orchestration>\n")


MAKERS = {"groovy": groovy_sr, "data": data_sr, "bsfn": bsfn_sr, "form": form_sr, "report": report_sr}
