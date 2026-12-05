# Studio

The web page and agent service. The agent runs here; paired runners execute its tool calls on the developers'
fat clients. Standard library only (Python 3.10+). For the pilot it runs on one machine; the production front end
moves to AWS later.

## Run it

```
cd studio\src
python -m jde_studio serve --config ..\studio.local.json
```

It prints a link with an access token, e.g. `http://localhost:8700/?token=...`. Open it in a browser.

`studio.example.json` uses the **mock** model, which needs no API key: it checks the runner, reads a table you
name (e.g. "show me F0010") and lists the results. Use it to try the whole flow.

## Settings (`studio.json`)

| Key | Meaning |
|---|---|
| `listen.host`, `listen.port` | Where the Studio listens (default `127.0.0.1:8700`). Use `0.0.0.0` only if runners on other machines must reach it |
| `public_url` | The address runners use, when it differs from what they connect to (e.g. behind a TLS proxy: `https://studio.example.com`) |
| `data_dir` | Database and access token (default `data`, next to the settings file) |
| `approval` | `writes` (default): approval card for any tool that is not read-only. `all`: approval card for every tool call |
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
