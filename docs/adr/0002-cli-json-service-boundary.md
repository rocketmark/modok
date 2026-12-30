# ADR-0002: CLI + JSON subprocess as the initial inter-plane service boundary; MCP deferred

Status: Accepted
Date: 2026-12-30
Amended by: `0011-llm-gateway-reuse-and-cross-plane-resource-contention.md` (extends this boundary to cover LLM gateway reuse, not only retrieve/recall/events)

## Context

Per ADR-0001, the controller must reach MODOK's retrieval/recall/ingest operations without importing MODOK internals. MODOK's HLD already names an MCP server as "two surfaces, one behavior" alongside the CLI, backed by a full LLD (`docs/llds/mcp-server.md`: four tools, stdio and HTTP transports, typed `McpError` mapping). The M0 audit found zero implementation — it was designed but never built, and has no EARS spec file.

Building the full speced MCP surface is real, non-trivial work (two transports, structured error mapping, lifecycle semantics) with no caller that needs it yet — the controller is a same-machine, Python-to-Python caller, which the MCP LLD's own stated audience ("non-Claude agents... that call tools over HTTP rather than via subprocess") doesn't describe.

## Decision

The controller calls `modok <command> --json` as a subprocess and parses stdout. This formalizes a pattern already proven in production: the Demo UI already does `child_process.spawn` against this CLI with JSON output (`ui/` API routes). `retrieve` already streams step-wise JSON (`{"step": ..., "data": ...}`, then a `complete` payload); `recall` already has `--json`. No new server code ships for M1 or M2.

Because this JSON shape is about to gain a second, independent caller (previously only the Demo UI depended on it), it needs for the first time: an explicit version marker, documented error/timeout behavior, and EARS coverage — currently it has none. See `docs/controller-high-level-design.md` § System Design and the new `CLI-JSON-*` spec family for the contract.

## Alternatives considered

- **Build the full MCP server now.** Rejected as unjustified upfront cost against today's one caller.
- **A new minimal HTTP/JSON API**, reusing the existing FastAPI process that already runs the webhook server. Rejected for now — no measured latency or connection-reuse problem exists yet to justify it. Revisit if subprocess-per-call overhead becomes a measured bottleneck, not a hypothetical one.

## Consequences

MCP stays exactly where it is today — fully speced, unimplemented — until a concrete non-Python or non-subprocess caller justifies building it. The CLI's JSON output moves from "UI convenience" to "versioned cross-process contract" and must be treated with the same care as any other public interface change from here on.
