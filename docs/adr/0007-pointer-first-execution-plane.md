# ADR-0007: Pointer-first memory discipline extends to the execution plane

Status: Accepted
Date: 2026-12-30

## Context

MODOK's core invariant: it "does not store full source files, full doc text, raw logs, raw ticket transcripts, secrets, or customer PII" — "Files are the source of truth." The execution plane now introduces its own durable state (ADR-0003) and work packets (`MODOK-Evolution-Plan.md` M3.5) that could, if not explicitly bound by the same rule, become a second place where repository or agent content quietly accumulates.

## Decision

**Clarified on PR review (2026-12-30): this ADR governs two different objects with two different lifecycles, which the original wording ran together.**

- **Durable architectural memory — the run ledger (ADR-0003).** Pointers only, always, for as long as the record exists: admission keys, repo/issue/PR references, commit SHAs, allowed paths, spec/property/proof reference IDs, artifact *locations* (not contents), authorization evidence pointers (ADR-0009), and verified outcome/status enums. Never: full ticket bodies, full file contents, model transcripts, or chain-of-thought. This is the claim the original Decision text was making, and it still holds without qualification.
- **Transient work packets (`MODOK-Evolution-Plan.md` M3.5).** A different kind of object: assembled fresh per worker call, from already-pointer-indexed sources, and consumed within that call's lifetime. A work packet **may legitimately contain bounded, narrowly-scoped source content** — code excerpts, spec text, diffs — because a model cannot perform inference over a pointer alone; it needs the referenced bytes actually present in its context. This is not a pointer-first violation, because the packet itself is not durable architectural memory. What the run ledger stores about a given packet is a pointer *to its construction* — budget used, paths included, content hash, pinned revision — never the packet's own content. If packet content is logged at all (for debugging), it goes to ordinary application logs outside both Quine and the run ledger, with its own retention/redaction policy, never treated as a new source of truth.

Where a work packet needs prose (an objective, acceptance-criteria text), that text is itself bounded and sourced from already-validated content — LID specs, issue title/summary — retrieved through the CLI/JSON boundary (ADR-0002), never freely retyped model output treated as a new source of truth.

## Alternatives considered

- **Logging full prompts/transcripts for debuggability.** Rejected as a default. If debugging needs them, they belong in ordinary application logs outside both Quine and the run ledger, with their own retention and redaction policy — not in durable architectural state.
- **Treating work packets as pointer-only too (no inlined content, ever).** Rejected — unworkable: a worker genuinely needs the bytes it's meant to reason about. The discipline that matters is that the *ledger* never absorbs what the *packet* legitimately carries.

## Consequences

An audit of either plane's **durable store** should never surface anything that isn't already a pointer back to Git, GitHub, or an already-validated graph fact. A work packet inspected *during* a run's execution will legitimately contain real source content — that is expected and is not a violation, as long as it never gets written into the run ledger as such. This extends the diagnostic plane's existing falsifiable Non-Goal to the new plane explicitly, with the packet/ledger distinction now stated rather than left to conflate the two.
