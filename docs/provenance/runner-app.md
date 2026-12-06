# Provenance: headless application runs (runner-app)

External functions and protocols used by `runner/src/jde_runner/webclient/` and `runner/src/jde_runner/features/app.py`
(tool `jde_app_run`).

**Status: extended feature, pending pre-release review.** The tool is off unless the policy's
`extended_features` lists `app_run`; when it is off, the tool is neither offered nor run.

## Why it exists

The fat client has no form engine of its own: it runs applications in its development web client, which reads the
application's specs from the client. That is the only way to run a new or changed application before it is
checked in and deployed. The documented AIS form service (`jde_ais_form`) runs on the AIS server and sees only
deployed objects, so it cannot test work in progress.

## Launch (`localweb.dll`, Tools 9.2.26)

| Function / position | Used for | Source |
|---|---|---|
| `createJDELaunchHTMLAPP(application, 1)` | Create the launch object | Named export of `localweb.dll` |
| Launch object methods at vtable offsets `0x28` (form), `0x38` (version), `0x70` (session user handle), `0x90` (build the URL), `0x08` (close) | Set the form, version and user; build the URL | Observation of `localweb.dll`, Tools 9.2.26 |
| Routine at RVA `0x3A80` | Compose the launch parameters (environment, role, sign-on value, client address, JDENET port) | Observation of `localweb.dll`, Tools 9.2.26 |
| Object field at `0x350` | The composed URL | Observation of `localweb.dll`, Tools 9.2.26 |
| Method `0x98` (opens a browser) | Never called | Observation of `localweb.dll` |
| jde.ini `[LOCALWEB]` (`webhostname`, `webport`, `AppServerInstalled`) | Which web server the URL points at | Customer's own client configuration |

The positions are kept per tools release in `webclient/launch.py` (`LAYOUTS`). A release without an entry is
refused; a new release needs its positions checked before an entry is added. The `ClientAddress` parameter is
rewritten to the local address that routes to the web server (Python `socket`, no packet sent).

## Form events (web client protocol)

Source for every row: the requests and answers of the web client's own pages (its JavaScript), observed in the
browser. They can change with a tools release.

| Interface | Used for |
|---|---|
| `GET <VCServlet launch URL>`; the form page (`JDEDTAFactory.createInstance(...)` with form id, state, stack and RID; controls by `TITLE`; `colLabels<grid>`, `gridData<grid>`, `treeData<grid>`, `colCheckOn/Off<grid>`; buttons and exits) | Open the form, read its state |
| `POST /jde/E1VirtualClient.mafService` with `formOID`, `stackId`, `stateId`, `RID`, `eventCount`, `<n>_cmd`, `<n>_ctrlID`, `<n>_ctrlVal`, `<n>_ctrlTitle` | One user action: `ctrlExit`, `comboChange`, button ids, `rowSelect`, `egr`/`gcChange`/`gcSelChange`/`ECBSelChanged` (grid cells), `gh` (hyperlink cell), `pcexpcol` (tree node), `mochk` (attachments), tab ids, `aqloadobjectallowaction` / `aqloadquerylist` (saved queries), `parallel` |
| Answer `{EVTS: [...]}`: event codes 1 and 12 (next or modal form), 19 (modal closed), 101/102 (control or tab page re-rendered), 113 and 220 (error colour), 4 (error summary), 200, 202, 203, 204, 205, 216, 217, 218, 223, 1200, 1223, 129, 702 | Update the form state |
| `GET /jde/E1Client.mafService?jdeLoginAction=LOGOUT...` | Sign off after the run |

## Protocols and formats

| Interface | Used for | Source |
|---|---|---|
| HTTP/1.1, cookies (Python `urllib`, `http.cookiejar`) | Web client session | IETF RFC 9110, RFC 6265 |
| HTML form encoding | Event posts | WHATWG HTML (application/x-www-form-urlencoded) |
| JavaScript object literals | Event answers, grid data | ECMA-262 (literal syntax only; parsed by `webclient/jsliteral.py`) |

## Removing it

Delete `runner/src/jde_runner/webclient/`, `features/app.py`, `"app"` in `features.FEATURE_MODULES` and `app_run`
in `config.EXTENDED_FEATURES`. Nothing else depends on it; the Studio falls back to asking the developer to test.
