# CLI/JSON Contract

## Context and Design Philosophy

Governs the versioned JSON envelope used by `modok` CLI commands whose stdout is consumed by another process, not just read by a human. Two such consumers exist today: the Demo UI (`ui/` API routes, via `child_process.spawn`) and, as of the M0 architectural review, the Execution Controller plane (`docs/controller-high-level-design.md`, `docs/adr/0002-cli-json-service-boundary.md`, `docs/adr/0011-llm-gateway-reuse-and-cross-plane-resource-contention.md`), which reaches MODOK exclusively through this contract rather than importing `modok.*` internals.

Before this LLD, `retrieve --json` output and `recall --json` output carried no version marker — a UI convenience, not a contract with a second independent, cross-process caller. M1.0 formalizes it as one, per ADR-0002's consequence: *"MCP's own stated audience... doesn't describe [the controller]... the controller calls `modok <command> --json` as a subprocess... this JSON shape is about to gain a second, independent caller... it needs for the first time: an explicit version marker, documented error/timeout behavior, and EARS coverage."*

Guiding principle: **every JSON object the CLI emits on a success path carries a top-level `schema_version` integer sibling key. On any non-zero exit, stdout carries no JSON at all** — not a partial object, not a truncated line. A consumer's contract is simple: non-zero exit code means don't parse stdout; zero (or `3`, partial-success for `ingest`) means stdout is exactly one well-formed JSON value (or, for `--stream`, a sequence of NDJSON lines each independently well-formed) that includes `schema_version`.

`schema_version` starts at `1`. It is incremented **only** when an existing field is renamed, retyped, removed, or has its documented invariant changed. Adding a new optional field at the same version is conformant — this is the ordinary "additive change is non-breaking" rule, stated explicitly here because it is the thing ADR-0002 asked this LLD to specify rather than leave assumed.

## Command Surface Affected

- `modok retrieve --project <slug> ...` (always emits JSON — no `--json` flag; see `docs/llds/cli.md`)
- `modok retrieve --project <slug> ... --stream` (NDJSON progress lines, then a final `"step": "complete"` line)
- `modok recall --project <slug> ... --json`

Not yet affected (no `--json`/JSON-emitting mode exists for these today; add `schema_version` to any of them the same way, the moment they gain one): `search --json`, `list --json`, `diagnose --json`.

## Envelope Shape

- `retrieve` (non-stream): `{"schema_version": 1, <DebugPacket fields...>}` — a sibling key merged into the existing bare `DebugPacket` dict, not a wrapper. A wrapper (`{"version": 1, "body": {...}}`) would force every existing consumer to add an unwrap step; see Decisions & Alternatives.
- `retrieve --stream`, each line: `{"schema_version": 1, "step": "<name>", "data": {...}}`
- `recall --json`: `{"schema_version": 1, "project": "<slug>", "nodes": [...]}`

## Module Layout

New `src/modok/cli/output.py`:
```python
CLI_JSON_SCHEMA_VERSION = 1
def json_out(obj: dict) -> str: ...  # json.dumps({"schema_version": ..., **obj})
```

This also corrects a pre-existing documentation/code drift found during the M0 audit: `docs/llds/cli.md`'s Module Layout has documented an `output.py` ("stdout formatters: `json_out()`, `tabular()`, `report_out()`") since early in this project's history, but the file was never created — commands formatted output inline or via `_output.py`'s narrower node-display helpers. This LLD creates `output.py` with `json_out()` specifically, as documented; `tabular()`/`report_out()` remain not-yet-extracted (still inline per-command) — out of scope for M1.0, noted here rather than silently left inconsistent.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Version placement | Top-level sibling key (`schema_version`) merged into the existing object | A wrapper object (`{"version": 1, "body": {...}}`) | A sibling key keeps every existing consumer's direct field access (`packet["anchors"]`, Demo UI's existing parsing) unaffected. A wrapper is a breaking change for the one live consumer that already exists, for no benefit this project needs yet. |
| Version format | Monotonic integer | Semver string (`"1.0.0"`) | A single-consumer-pair contract (today: Demo UI and the controller, both first-party, both upgraded by the same operator) doesn't need semver's major/minor distinction — that matters when independent third parties upgrade at different paces. Revisit if that ever becomes true here. |
| Scope at M1.0 | `retrieve` and `recall` only | All CLI JSON-emitting commands | Matches the Evolution Plan's M1.0 scope exactly; other commands gain `schema_version` via `json_out()` the moment they need this contract, not speculatively now. |

## Open Questions & Future Decisions

None identified during implementation. Append here if found during M1.2a/M1.2b/M4 work that depends on this contract.

## References

- `docs/llds/cli.md` — the CLI LLD this one narrows
- `docs/specs/cli.md` — `CLI-RET-*`, `CLI-REC-*` specs this doesn't replace
- `docs/adr/0002-cli-json-service-boundary.md`
- `docs/adr/0011-llm-gateway-reuse-and-cross-plane-resource-contention.md`
- `docs/controller-high-level-design.md` § CLI/JSON contract
