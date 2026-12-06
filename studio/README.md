# Studio

The web page and agent service. The agent runs here; paired runners execute its tool calls on the developers'
fat clients. Standard library only (Python 3.10+). For the pilot it runs on one machine; the production front end
moves to AWS later.

## Run it

```
cd studio\src
python -m jde_studio serve --config ..\studio.local.json
```

The Studio uses **jdekit** (the object generators) from the repository layout (`jdekit/src` next to `studio/src`)
when it is not installed. Elsewhere, install it (`pip install -e jdekit`) or point `JDEKIT_PATH` (or `PYTHONPATH`)
at the folder that contains the `jdekit` package, e.g. `set PYTHONPATH=C:\jde_ai_studio\jdekit\src`.

It prints a link with an access token, e.g. `http://localhost:8700/?token=...`. Open it in a browser.

`studio.example.json` uses the **mock** model, which needs no API key: it checks the runner, reads a table you
name (e.g. "show me F0010") and lists the results. Use it to try the whole flow.

## Settings (`studio.json`)

| Key | Meaning |
|---|---|
| `listen.host`, `listen.port` | Where the Studio listens (default `127.0.0.1:8700`). Use `0.0.0.0` only if runners on other machines must reach it |
| `public_url` | The address runners use, when it differs from what they connect to (e.g. behind a TLS proxy: `https://studio.example.com`) |
| `data_dir` | Database and access token (default `data`, next to the settings file) |
| `approval` | `writes` (default): approval card for any tool that is not read-only (runner tools with `readOnlyHint: false`, `jde_install`). `all`: approval card for every tool call |
| `model.provider` | `mock`, `anthropic` (Messages API) or `openai` (OpenAI-compatible Chat Completions; most gateways) |
| `model.model` | The provider's model name |
| `model.base_url` | Optional; for gateways or other OpenAI-compatible providers |
| `model.api_key_env` | Environment variable that holds the API key (default `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`) |
| `model.max_tokens`, `model.timeout_seconds` | Optional limits |

Examples:

```json
{"model": {"provider": "anthropic", "model": "<model name>"}}
{"model": {"provider": "openai", "model": "<model name>", "base_url": "https://<gateway>/v1", "api_key_env": "MY_GATEWAY_KEY"}}
```

The API key is only read from the environment, never from the settings file.

## Development workflow

With a runner in build mode (local policy `mode: build`), the agent can develop objects. It is offered the runner's
tools for agents plus the Studio's own tools:

| Studio tool | What it does |
|---|---|
| `jde_build_kinds`, `jde_build_help` | What can be generated, and the definition format of a kind |
| `jde_build` | Generates a PAR (or version specs zip) with jdekit, validates it, compares it with the current object, keeps it as an **artifact** and shows a **review card** |
| `jde_orch_build` | The same for orchestrations (Orchestrator Studio import zip) |
| `jde_review` | Summary, event rules, validation and the diff of an artifact against the current object |
| `jde_view_spec`, `jde_compare` | Describe an object as it is checked in now; compare it between path codes |
| `jde_confirm_scope` | **Scope card**: the developer confirms the OMW project(s) and object names; the runner records the scope |
| `jde_install` | Installs an artifact through the runner (PAR, version specs or orchestration); needs an **approval card** |
| `jde_ask_developer` | **Action card**: a step the developer does (e.g. "build B55DEMO1 in BusBuild, then confirm"), answered Done or Failed with a note |

The usual loop: read the existing objects, confirm the scope, build, review (the developer answers the review card
with **Looks good** or **Request changes**; a change request goes to the assistant as a message), install
(approval card bound to the artifact's SHA-256), then compile C business functions in BusBuild when asked and
test. Nothing is ever checked in or promoted by the Studio. Artifacts are listed above the conversation; each
can be reviewed (summary, event rules, validation, diff) and downloaded. Details: [docs/studio-dev.md](../docs/studio-dev.md).

## Pair a runner

1. In the Studio page, click **Pair a runner**. It shows a one-time code (valid 15 minutes), or run
   `python -m jde_studio pair-code --config ...`.
2. On the fat client: `python -m jde_runner pair --profile ... --policy ... --studio http://<studio host>:8700 --code <code>`
3. Then keep the link open: `python -m jde_runner connect --profile ... --policy ...`

## Tests

```
cd studio
python -m unittest discover -s tests -t .
```

The tests use an in-process fake runner, a scripted model and a demo jdekit builder; `test_e2e` and
`test_web_dev` also pair the real runner package (fake backend) over the link.
