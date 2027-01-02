# Controller: OODA Comparative Effectiveness Benchmark (M4F.0/M4F.3)

## Context and Design Philosophy

`docs/adr/0017`'s original framing risked answering only "does the new mechanism fire" rather than "does MODOK provide measurable engineering value." The operator's independent review asked for something stronger, across two rounds: round 1 established the three-arm design below; round 2 found and closed five validity gaps in that design — a credible (not handicapped) comparator, equivalent scoring across arms, pinned conditions, corpus-before-behavior-change sequencing, a real-ticket component, and honest negative/inconclusive reporting.

## Three-arm design

All three arms run the **same fixture/ticket corpus**, the **same underlying model** (via the same oMLX/Bifrost backend, same model identifier, same sampling parameters — e.g. `temperature=0.0`, unchanged from M4.6's own finding that this matters for reproducibility), the **same resource profile** (repair attempts, wall-clock, token budget), and are scored against the **same verification command** (`pytest --junitxml=...`, full suite, unmodified) — satisfying "comparable tasks, models, resource budgets and verification criteria" by construction.

| Arm | Context construction | Writable scope | Re-orientation on verification failure |
|---|---|---|---|
| **A — Ordinary exploration** | No work packet, no LID-anchor resolution. The worker receives the ticket's objective text, its acceptance criteria, and an explicit statement of the verification command — identical information to arms B/C minus the curated reference set — plus the *existing* `read_file`/`text_search`/`git_diff` capabilities to explore freely. | The run's own worktree root (the same isolation boundary every other run already has — CTRL-PROP-012/015, unchanged) — **not** artificially narrowed to a pre-filtered subset, so Arm A is never handicapped relative to what a person reaching for these same tools would actually have. | None — a `VERIFYING` failure redispatches unchanged, as it always has. |
| **B — MODOK today (pre-M4F.2)** | The existing context compiler/work packet/retrieval ladder (M3/M4C), unchanged. | `_allowed_paths_from(compiled)` — the same existing derivation. | None — M4F.2's mechanism disabled. |
| **C — MODOK + M4F.2** | Identical to Arm B. | Identical to Arm B. | Active. |

**Credibility of Arm A (independent-review finding, round 2):** the round-1 design was checked for unintended handicaps and revised — Arm A is given the *same* objective, acceptance-criteria text, and verification-command knowledge as B/C (the only difference is how initial *reference material* is assembled, not what the worker is told to do or verify against), and its writable scope is the full worktree, not a narrowed slice. It reuses `orchestrator._advance_run`/`run_executing_step`/`run_verifying_step` **unchanged** — only `_build_packet`'s input (which references get compiled into the packet) differs, via a swapped packet-construction function, not a new execution loop. **This keeps Arm A from requiring a separate agent framework**: it is the same state machine, the same capability registry, the same worker contract, with one different upstream context-assembly step.

**Equivalent scoring across arms (independent-review finding, round 2):** verified-completion for every arm uses the *identical* check — `parse_junit_outcome`'s positive pass confirmation for the ticket's specific targeted test (`docs/llds/ctrl-ooda-decision.md`), never a looser check for Arm A just because it lacks an `ooda_decisions` row. Arm A still runs with `--junitxml` enabled (the same additive flag) so the same positive-confirmation machinery applies without modification.

**Pinned conditions (independent-review finding, round 2):** before any arm is dispatched, the harness asserts all three resolve to the *same* `ResourceProfile` object, the *same* pinned base revision (`pinned_commit`), and the *same* model-invocation parameters (model identifier, temperature, any other sampling parameter the gateway accepts) — any divergence fails the benchmark run outright rather than silently producing an uncontrolled comparison.

## Benchmark corpus (independent-review finding, round 2)

**Sequencing:** the corpus — which tickets, how many, which defect classes — is **finalized as part of M4F.0, before M4F.2 is implemented**, not adapted afterward. This is a methodological commitment, not merely an implementation convenience: choosing or tuning the corpus with knowledge of M4F.2's actual behavior would bias the comparison toward whatever the new mechanism happens to handle well.

**Composition — controlled fixtures *and* real tickets, not fixtures alone:**

- **Controlled fixtures** (deterministic, reproducible, author-constructed — e.g. the withheld-file pattern M4C's own gate test already established) isolate the *mechanism-level* claim: did re-orientation correctly identify and retrieve the right evidence. These alone cannot establish *engineering value* — only that the circuit works as designed.
- **Real engineering tickets**, drawn from an already-enrolled project, supplement the fixtures to test *actual* value on defects nobody hand-crafted for this mechanism. Reuses the existing pilot-sequencing discipline (`docs/controller-high-level-design.md` § Pilot and rollout sequencing) unchanged: fixture-based proof of the mechanism comes first (as it already must, per that section), and any real-ticket benchmarking runs only against the already-confirmed pilot project under the same fixture-first gate every other milestone's real-repository work already passes through — no new pilot/authorization rule is introduced for this purpose.

## Metrics (M4F.3)

Computed identically across all three arms, from data each arm already produces:

- **Verified-completion rate** — the shared `parse_junit_outcome` check, identical for every arm (above).
- **Context efficiency** — tokens per verified completion, from M4G's existing `usage_events` reconciliation, unmodified.
- **Unnecessary/repeated-action count** — `context_retrieval_count` and (arm C only) `repeated_unproductive` rows for B/C; the existing capability-call logging's own repeat-count for arm A's equivalent `read_file`/`text_search` calls.
- **Wall-clock and repair-attempt count per verified completion** — `retry_count`/`execution_started_at`, unmodified.

**Honest reporting of negative and inconclusive results (independent-review finding, round 2):** the harness's report format includes every arm's result for every corpus item — a ticket where Arm A outperforms Arm C, or where Arm C shows no measurable improvement over Arm B, is reported exactly like a favorable result, never omitted or relegated. The report groups results by (B)-vs-(A), (C)-vs-(B), (C)-vs-(A) but draws no aggregate pass/fail verdict across the whole corpus — per-item results stand on their own, and the report states explicitly when a result is inconclusive (e.g., too few corpus items of a given defect class to support a claim) rather than rounding an ambiguous result into a directional one.

**M4F.3 establishes empirical baselines from this comparison; it does not assert a numeric success threshold**, and **does not claim to have solved M3.5/M3.7's evidence-ranking problem** — a (C)-vs-(A) improvement demonstrates MODOK's overall value on this corpus; it says nothing about whether M3's specific ranking approach is itself optimal.

## Decisions & Alternatives

1. **Three arms, not one, and Arm A reuses existing capabilities/execution loop rather than a bespoke "naive agent" framework** — the minimum comparator that is both real (an actual alternative available today) and cheap to build (no new infrastructure).
2. **Arm A's writable scope is the full worktree, not a pre-filtered subset** — round-2 correction; a narrower scope would have silently handicapped the comparator relative to what a real alternative actually offers.
3. **Corpus composition is fixtures *and* real tickets, sequenced before M4F.2's implementation** — round-2 addition; fixtures alone would only demonstrate the mechanism works, never that it is worth having.
4. **The harness reports every result, favorable or not, with no aggregate verdict** — round-2 addition, directly closing the risk of the benchmark being (or appearing to be) selectively favorable.

## Open Questions & Future Decisions

### Resolved (round 2)

- Arm A's credibility (same objective/criteria/verification knowledge, full writable scope, no separate framework).
- Equivalent scoring (shared `parse_junit_outcome` check across all three arms).
- Pinned conditions, asserted before dispatch, not merely intended.
- Corpus sequencing (finalized at M4F.0, before M4F.2) and composition (fixtures + real tickets).
- Honest negative/inconclusive reporting as an explicit report-format requirement.

### Deferred

- The exact fixture-ticket count and which enrolled project's real tickets are used is an implementation-time decision, not fixed by this LLD.
- Whether a fourth arm (naive file listing + re-orientation) would further decompose "context curation value" from "re-orientation value" — noted, not committed to.

## References

- `docs/adr/0017-evidence-driven-ooda-execution.md` (both addenda)
- `docs/specs/ctrl-ooda-benchmark.md`
- `docs/llds/ctrl-ooda-decision.md` (the mechanism Arm C exercises; `parse_junit_outcome` reused for scoring all three arms)
- `docs/controller-high-level-design.md` § Pilot and rollout sequencing (reused unchanged for the real-ticket component)
- `docs/llds/ctrl-benchmark.md` (M4.6's existing benchmark-harness precedent)
