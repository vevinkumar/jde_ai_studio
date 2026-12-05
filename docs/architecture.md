# Architecture

The Studio (cloud) runs the agent. The runner on the developer's fat client only executes tools.

```
Studio (cloud)                                   Customer network
  web UI, agent loop, approvals,                   runner (tray app in the developer's session)
  generators, audit history         <-- WSS/mTLS --  local policy, audit log, job queue
                                       outbound      kernel calls through the signed-in E1 session
                                       only
```

## What runs where

| Studio | Runner |
|---|---|
| Agent loop, prompts, playbooks, instance profiles | Read tools: tables, views, metadata |
| PAR generation and validation, review views | Executes signed commands; checks PAR hashes |
| Approval cards, audit history, command signing | Local policy check, local audit log |

## Runner design

* **MCP is the contract.** The runner exposes its tools as an MCP server. In phase 1 it speaks stdio (Claude
  Desktop, VS Code); the Studio connection carries the same messages over an outbound WebSocket.
* **One kernel job at a time.** Each tool call runs in a short-lived worker process attached to the signed-in
  session, so a kernel fault never takes the server down. A call waits up to `wait_seconds`, then returns a job
  id to poll with `jde_job_status`.
* **Policy is local.** `policy.json` is owned by the customer's CNC administrator. The Studio cannot widen it.
* **Release scope.** Only Tools 9.2.26.x is supported. The client binaries carry no release number, so the
  installer declares the release (from Help > About) in the profile, and the runner refuses any other value.

## Misuse controls (planned for the Studio connection)

| Risk | Control |
|---|---|
| Harmful command from the agent or a compromised Studio | Commands signed per tenant and runner, with expiry and nonce; allowlisted calls; refused actions enforced locally |
| Approved command differs from what runs | Approval bound to exact arguments and PAR hash |
| Cross-tenant access | Per-runner mTLS certificate, tenant-scoped commands, no inbound connections |
| Tampering with the runner | Signed binary with integrity check, EULA, server-side audit |
