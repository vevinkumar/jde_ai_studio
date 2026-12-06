# JDE AI Studio

AI-assisted development for JD Edwards EnterpriseOne. A cloud portal hosts the agent; a small **runner** on each
developer's E1 fat client executes the agent's tool calls through the developer's signed-in session.

| Part | Folder | Status |
|---|---|---|
| Runner (fat client side) | [`runner/`](runner/README.md) | Read, run and build tools over MCP (stdio) and over the Studio link |
| Studio (portal and agent) | [`studio/`](studio/README.md) | Chat, agent loop, approvals, scope and developer cards, build → review → install, pluggable model |
| Configuration examples | [`profiles/`](profiles/) | Instance profile and local policy |
| Object kit | [`jdekit/`](docs/jdekit.md) | PAR files, spec layouts, event rules, generators, validation, orchestrations |
| Documentation | [`docs/`](docs/) | [Architecture](docs/architecture.md), [configuration](docs/configuration.md), [contracts](docs/contracts.md), [runner development tools](docs/runner-dev.md), [runner build tools](docs/runner-build.md), [AIS and orchestrations](docs/ais-orch.md), [orchestration guide](docs/orchestration-guide.md), [Studio development flow](docs/studio-dev.md), [applications and versions](docs/jdekit-appl.md), [application runs and compiling](docs/runner-app-compile.md) |

Supported release: **EnterpriseOne Tools 9.2.26.x** on a 64-bit Windows fat client.

Every external interface the product relies on is listed with its source in [PROVENANCE.md](PROVENANCE.md).
