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

## Local policy (`policy.json`)

Owned by the customer's CNC administrator. The Studio cannot change it.

| Key | Meaning |
|---|---|
| `mode` | `read` (phase 1) or `build` |
| `allowed_datasources` | Override data sources a query may name; `*` patterns allowed. Queries without an override use the signed-in mapping |
| `write_environments` | Environments where build actions may run (build mode) |
| `project_patterns` | OMW projects build actions may change (build mode) |
| `custom_system_codes` | System codes for new object names (default 55-59) |
| `refused_actions` | Actions refused whatever the Studio sends; check-in, promote, delete, status change, transfer and loading a project from a PAR are always refused |

## Running

```
cd runner
python -m jde_runner probe  --profile ..\profiles\my.profile.local.json --policy ..\profiles\my.policy.local.json
python -m jde_runner query  --profile ... --policy ... F0010 --cols CO,NAME --max 10
python -m jde_runner serve  --profile ... --policy ...       MCP server on stdio
```

Claude Desktop or VS Code: command = the 64-bit Python, args = `-m jde_runner serve --profile ... --policy ...`,
working directory = `runner\src` (or install the package with `pip install -e runner`).
