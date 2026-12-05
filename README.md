# JDE AI Studio

AI-assisted development for JD Edwards EnterpriseOne. A cloud portal hosts the agent; a small **runner** on each
developer's E1 fat client executes the agent's tool calls through the developer's signed-in session.

| Part | Folder | Status |
|---|---|---|
| Runner (fat client side) | [`runner/`](runner/README.md) | Read-only tools over MCP (stdio) and over the Studio link |
| Studio (portal and agent) | [`studio/`](studio/README.md) | Local pilot: chat page, agent loop, approvals, pluggable model |
| Configuration examples | [`profiles/`](profiles/) | Instance profile and local policy |
| Documentation | [`docs/`](docs/) | Architecture, configuration |

Supported release: **EnterpriseOne Tools 9.2.26.x** on a 64-bit Windows fat client.

Every external interface the product relies on is listed with its source in [PROVENANCE.md](PROVENANCE.md).
