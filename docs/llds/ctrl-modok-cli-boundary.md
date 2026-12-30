# Controller: modok CLI/JSON Subprocess Boundary

*Execution Controller plane. Implements the consumer side of `docs/adr/0002-cli-json-service-boundary.md` — every call the controller makes into the diagnostic plane goes through this one module, never a direct `modok.*` import.*

## Context and Design Philosophy

`docs/controller-high-level-design.md § CLI/JSON contract` lists what this plane requires of the boundary: an explicit schema/version marker, defined non-zero-exit/malformed-JSON handling, and a timeout — rather than assuming they're already enforced just because M1.0 added `schema_version` to the diagnostic plane's output. This module is where those requirements are actually checked, once, so every caller (M1.2b today; M1.3's reconciliation sweep and M4's `llm-complete` later) gets them for free instead of re-implementing subprocess handling per call site.

## Module Layout

```
controller/src/modok_controller/modok_cli.py
    ModokCliError(Exception)
    call_modok_json(args: list[str], *, timeout: float = 30.0) -> dict
```

`call_modok_json` runs `modok <args> --json`, and raises `ModokCliError` — never lets a caller silently treat a failure as success — for: a timeout, a non-zero exit code, malformed JSON on stdout, a missing `schema_version` key, or a `schema_version` this module doesn't know how to handle (currently anything other than `1`). On success, returns the parsed JSON object unmodified.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Version check strictness | Reject any `schema_version != 1` outright | Accept `>= 1`, assume forward compatibility | Per `docs/specs/cli-json-contract.md` CLI-JSON-005, only *additive* changes keep the same version — anything requiring a bump is a breaking change by definition. Accepting unknown versions optimistically would silently misparse exactly the case the version marker exists to catch. |
| Subprocess invocation | `subprocess.run(["modok", *args, "--json"], ...)`, relying on `modok` being on `PATH` | Resolve the diagnostic plane's venv/interpreter path explicitly | Simplicity for now — both packages are expected to be installed into the same environment or the operator's `PATH` during this phase of the project. Revisit if the two packages are ever deployed with separably-versioned environments. |
| Error type | A single `ModokCliError` for every failure mode | Distinct exception subclasses per failure (timeout vs. non-zero exit vs. malformed JSON) | Every caller observed so far (M1.2b) treats all of these identically — "the boundary call failed, handle it as a boundary failure" — distinct subclasses would be unused complexity until a caller actually needs to branch on failure kind. |

## References

- `docs/adr/0002-cli-json-service-boundary.md`
- `docs/specs/cli-json-contract.md`
- `docs/controller-high-level-design.md` § CLI/JSON contract
