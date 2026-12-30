# ADR-0007: Pointer-first memory discipline extends to the execution plane

Status: Accepted
Date: 2026-12-30

## Context

MODOK's core invariant: it "does not store full source files, full doc text, raw logs, raw ticket transcripts, secrets, or customer PII" — "Files are the source of truth." The execution plane now introduces its own durable state (ADR-0003) and work packets (`MODOK-Evolution-Plan.md` M3.5) that could, if not explicitly bound by the same rule, become a second place where repository or agent content quietly accumulates.

## Decision

The controller's SQLite run/task store and its work packets hold **pointers only**: admission keys, repo/issue/PR references, commit SHAs, allowed paths, spec/property/proof reference IDs, artifact *locations* (not contents), and verified outcome/status enums. They never hold: full ticket bodies, full file contents, model transcripts, or chain-of-thought. Where a work packet needs prose (an objective, acceptance-criteria text), that text is bounded and sourced from already-validated content — LID specs, issue title/summary — retrieved through the CLI/JSON boundary (ADR-0002), never freely retyped model output treated as a new source of truth.

## Alternatives considered

- **Logging full prompts/transcripts for debuggability.** Rejected as a default. If debugging needs them, they belong in ordinary application logs outside both Quine and the run ledger, with their own retention and redaction policy — not in durable architectural state.

## Consequences

An audit of either plane's durable store should never surface anything that isn't already a pointer back to Git, GitHub, or an already-validated graph fact. This extends the diagnostic plane's existing falsifiable Non-Goal to the new plane explicitly, rather than leaving it implicit.
