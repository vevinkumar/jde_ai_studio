# Provenance: Studio

External functions, formats and interfaces the Studio (`studio/`) relies on. The Studio has no kernel access;
JD Edwards formats are produced and read by jdekit and the runner, whose provenance files list their sources.

| Interface | Used for | Source |
|---|---|---|
| WebSocket (RFC 6455) | Runner link (`wire.py`) | IETF RFC 6455 |
| HMAC-SHA256 (RFC 2104) | Signed commands, results and handshakes | IETF RFC 2104, Python `hmac` |
| SHA-256 (FIPS 180-4) | Artifact and export integrity (`sha256` next to every base64 content) | NIST FIPS 180-4, Python `hashlib` |
| Base64 (RFC 4648) | Binary content in JSON (PARs, version specs, orchestration zips, source files) | IETF RFC 4648, Python `base64` |
| JSON (RFC 8259) | API, tool results, stored cards and artifacts | IETF RFC 8259 |
| HTTP `Content-Disposition` (RFC 6266) | Artifact downloads | IETF RFC 6266 |
| Model Context Protocol tool results and annotations (`content`, `isError`, `readOnlyHint`) | Runner tool results and tool listing; `audience` is this product's own annotation | MCP specification |
| SQLite | Studio database (cards, artifacts, command log) | SQLite documentation, Python `sqlite3` |
| Anthropic Messages API | Model provider `anthropic` | Anthropic API documentation |
| OpenAI Chat Completions API | Model provider `openai` (and compatible gateways) | OpenAI API documentation |
| HTML `dialog` element, Fetch API, Blob URLs | Review dialog and downloads in the web page | WHATWG HTML and Fetch standards |
| PAR files, version specs zips, orchestration import zips | Stored and passed through unchanged; generated and read by jdekit | See `docs/provenance/jdekit.md` |
| Runner tools (`jde_spec_export`, `jde_dd_item`, `jde_scope_set`, `jde_omw_restore_par`, `jde_omw_version_specs`, `jde_orch_import`, `jde_job_status`) | Called by Studio tools | `docs/contracts.md` section 1 (this product) |
