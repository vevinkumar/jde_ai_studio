# Configuration

The runner reads two files. Keep machine-specific copies as `*.local.json` (ignored by git).

## Instance profile (`profile.json`)

Describes the E1 client on this machine. Written by whoever installs the runner.

| Key | Required | Meaning |
|---|---|---|
| `name` | yes | Short name of the instance, shown in the audit log |
| `tools_release` | yes | The client's Tools release as shown in Help > About; must be `9.2.26` or `9.2.26.x`. The client binaries carry no release number, so the runner takes this value as declared |
| `client.system_bin` | for `jdb` | The client's `system\bin64` folder (contains `jdekrnl.dll`) |
| `backend` | yes | `jdb` (the signed-in fat client) or `fake` (offline fixture, for tests and demos) |
| `fake_fixture` | for `fake` | JSON file with tables and rows |
| `runner.work_dir` | no | Folder for job files and the audit log (default `work`, relative to the profile) |
| `runner.wait_seconds` | no | How long a tool call waits before returning a job id (default 45) |
| `runner.job_timeout_seconds` | no | A job is stopped after this many seconds (default 900) |
| `runner.max_rows` | no | Upper limit for rows returned by one query (default 5000) |

### Feature sections of the profile

| Section | Key | Meaning |
|---|---|---|
| `omw` | `save_pathcode`, `save_datasource`, `release` | Required for the OMW tools: the save location path code, its central objects data source, and the release (e.g. E920) |
| `omw` | `project_type`, `project_severity` | Optional values for new projects (default 02 and 11) |
| `ube` | `batch_datasource` | Server map data source that holds the batch job table (F986110), for `jde_ube_jobs` |
| `ube` | `print_queue` | The client's print queue folder, for local UBE outputs |
| `dev` | `include_dirs`, `central_datasource`, `jde_ini` | Optional overrides: BSFN header folders, the central objects data source, the client's jde.ini |
| `ais` | `url`, `user`, `environment`, `role`, `timeout_seconds` | The DV AIS server for form requests and orchestrations. Store the password with `python -m jde_runner ais-login` (Windows Credential Manager) |
| `ais` | `allow_http`, `proxy`, `ca_file` | Optional: allow plain http (not recommended), an HTTP proxy, a CA bundle |
| `app_run` | `proxy` (`system` or `none`), `timeout_seconds` | Optional, for `jde_app_run`: how to reach the local web client (default: the system proxy settings, 180 seconds) |
| `compile` | `vcvars` | Required for `jde_compile`: path of the client's `vcvars64.bat` (Visual Studio) |
| `compile` | `cflags`, `timeout_seconds`, `read_timeout_seconds` | Optional: compiler flags (default: BusBuild's 64-bit business function flags), build timeout (600), one read of BusBuild's window (180) |

## Local policy (`policy.json`)

Owned by the customer's CNC administrator. The Studio cannot change it.

| Key | Meaning |
|---|---|
| `mode` | `read` (phase 1) or `build` |
| `allowed_datasources` | Override data sources a query may name; `*` patterns allowed. Queries without an override use the signed-in mapping |
| `write_environments` | Environments where build actions may run (build mode) |
| `project_patterns` | OMW projects build actions may change (build mode) |
| `custom_system_codes` | System codes for new object names (default 55-59) |
| Build mode | Write tools are listed only with `mode: build`. They also need the signed-in (or AIS) environment in `write_environments`, the project to match `project_patterns` and to be the confirmed project, and every object name to be custom (55-59) and in the confirmed scope. Rows are written only to F55-F59 tables |
| `refused_actions` | Actions refused whatever the Studio sends; check-in, promote, delete, status change, transfer and loading a project from a PAR are always refused |
| `extended_features` | Extended features to switch on (default: none; see PROVENANCE.md). `app_run`: headless application runs (`jde_app_run`); `busbuild`: NER/TER C generation, compile and link (`jde_compile`). A tool whose feature is not listed is neither offered nor run. See [PROVENANCE.md](../PROVENANCE.md) before switching one on |

## Running

```
cd runner
python -m jde_runner probe  --profile ..\profiles\my.profile.local.json --policy ..\profiles\my.policy.local.json
python -m jde_runner query  --profile ... --policy ... F0010 --cols CO,NAME --max 10
python -m jde_runner serve  --profile ... --policy ...       MCP server on stdio
```

Claude Desktop or VS Code: command = the 64-bit Python, args = `-m jde_runner serve --profile ... --policy ...`,
working directory = `runner\src` (or install the package with `pip install -e runner`).
