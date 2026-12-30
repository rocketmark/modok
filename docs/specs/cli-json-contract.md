# CLI/JSON Contract Specs

Specs for the versioned JSON envelope shared across `modok` CLI commands whose stdout is a cross-process contract, not just human-readable output.

LLD: `docs/llds/cli-json-contract.md`

---

## Test Level Convention

See `docs/testing-standard.md` for full definitions.

- **[U]** — Unit test with mocked dependencies.

---

## Envelope

- [x] **CLI-JSON-001** [U]: On every successful (exit `0`) `modok retrieve` invocation without `--stream`, the system shall include a top-level `schema_version` integer field (currently `1`) alongside the `DebugPacket` fields in the JSON object printed to stdout.
- [x] **CLI-JSON-002** [U]: On every successful `modok retrieve --stream` invocation, each NDJSON line printed to stdout — both progress lines and the final `"step": "complete"` line — shall include a top-level `schema_version` integer field.
- [x] **CLI-JSON-003** [U]: On every successful `modok recall --json` invocation, the JSON object printed to stdout shall include a top-level `schema_version` integer field alongside `project` and `nodes`.
- [x] **CLI-JSON-004** [U]: When `modok retrieve`, `modok retrieve --stream`, or `modok recall --json` exits non-zero, the system shall not have written any JSON to stdout prior to that point — a consumer observing a non-zero exit code shall never need to parse partial or malformed stdout content.
- [x] **CLI-JSON-005** [U]: `schema_version` shall be incremented only when an existing field's name, type, or documented invariant changes or is removed; adding a new optional field at the same `schema_version` is conformant and does not require a version bump. (Documentation-only policy spec, verified by confirming the current value is `1` and by code review at each future schema change — not independently testable as a single runtime assertion.)
