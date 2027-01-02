# Controller: OODA Comparative Effectiveness Benchmark (M4F.0/M4F.3)

## Context and Design Philosophy

`docs/adr/0017`'s original framing risked answering only "does the new mechanism fire" rather than "does MODOK provide measurable engineering value." The operator's independent review asked for something stronger: M4F.0 must establish both MODOK's existing baseline *and* a meaningful ordinary-repository-exploration baseline, under comparable tasks/models/budgets/verification, and M4F.3 must determine whether MODOK provides measurable value, not merely whether M4F.2's circuit fires.

**Investigated, not assumed:** a single MODOK-with-the-feature-on-vs-off comparison would show M4F.2's own incremental effect, but would not speak to whether MODOK's *existing* structured approach (context compiler, work packet, retrieval ladder) is itself providing value over a simpler approach — exactly the broader question the operator's review raised. Building a full, independent "generic coding agent" comparator, on the other hand, would need new infrastructure (unrestricted exploration, a separate harness identity) this milestone's own scope constraints rule out. The design below resolves this with a **three-arm comparison**, reusing only existing capabilities, run as a benchmarking harness (analogous to M4.6's `modok-controller benchmark` command) — never part of the production controller's runtime path.

## Three-arm design

All three arms run the **same fixture ticket set**, the **same underlying model** (via the same oMLX/Bifrost backend), the **same resource profile** (repair attempts, wall-clock, token budget), and are scored against the **same verification command** (`pytest`, full suite, unmodified) — satisfying "comparable tasks, models, resource budgets and verification criteria" directly, by construction rather than by separate calibration.

| Arm | Context construction | Re-orientation on verification failure |
|---|---|---|
| **A — Ordinary exploration** | No work packet, no LID-anchor resolution. The worker is given the ticket's objective text and the *existing* `read_file`/`text_search`/`git_diff` capabilities directly, with no curated reference set — it must locate relevant files itself, within the same iteration/wall-clock bounds M4C/M4G already define. | None — a `VERIFYING` failure redispatches unchanged, as it always has. |
| **B — MODOK today (pre-M4F.2)** | The existing context compiler/work packet/retrieval ladder (M3/M4C), unchanged. | None — M4F.2's mechanism disabled for this arm. |
| **C — MODOK + M4F.2** | Identical to Arm B. | M4F.2's contradiction-triggered re-orientation active. |

- **(B) vs (A)** isolates the value of MODOK's *existing* structured context approach, independent of anything M4F adds.
- **(C) vs (B)** isolates M4F.2's own incremental value — the comparison the original proposal limited itself to.
- **(C) vs (A)** is the total, end-to-end value claim: does MODOK, as extended by this milestone, meaningfully outperform a worker simply turned loose on the repository with the same tools and the same budget.

**Explicitly not built:** a new capability type for Arm A (it reuses the existing three read-only capabilities exactly as registered); a new resource-governance path (all three arms resolve the same `ResourceProfile`, unchanged); a persistent "benchmark mode" flag in the production controller (the harness constructs and drives these three run configurations itself, the same way `modok-controller benchmark` already drives real runs for measurement purposes without becoming a new production code path).

## Metrics (M4F.3)

Computed identically across all three arms, from data each arm already produces:

- **Verified-completion rate** — fraction of fixture tickets reaching `REVIEW_READY` with a genuinely passing targeted test (reusing `target_criterion_verified`'s own non-overclaiming definition for arms B/C; for arm A, reusing the same full-suite-pass + targeted-test-identity check, computed by the harness rather than `ooda_decisions` since arm A does not populate that table).
- **Context efficiency** — total tokens consumed per verified completion (reusing M4G's existing `usage_events` reconciliation, unchanged, for every arm).
- **Unnecessary/repeated-action count** — reusing `context_retrieval_count` and (for arm C only) `repeated_unproductive` rows; arms A/B are scored by repeated identical `read_file`/`text_search` calls (already recorded by the existing capability registry's own call logging) as their equivalent signal.
- **Wall-clock and repair-attempt count per verified completion** — reusing the existing `retry_count`/`execution_started_at` columns, unchanged.

**M4F.3 establishes empirical baselines from this comparison; it does not assert a numeric success threshold** (per the architectural review's own instruction) and **does not claim to have solved M3.5/M3.7's evidence-ranking problem** — a (C)-vs-(A) improvement demonstrates MODOK's overall value; it says nothing about whether M3's *specific* ranking/prioritization approach is itself optimal, which remains a separate, open question this benchmark's data can inform but does not resolve.

## Decisions & Alternatives

1. **Three arms, not one.** A single (C)-vs-(B) comparison was the original, narrower proposal. Rejected as insufficient once the operator's review distinguished "does MODOK provide value" from "does the new mechanism work" — those are different claims requiring different control groups.
2. **Arm A reuses existing read-only capabilities directly, with no curated work packet**, rather than building a separate "naive agent" framework. This is the chosen way to keep the comparator real (an actual alternative a user could otherwise reach for) without violating the narrow-scope mandate.
3. **The harness is benchmarking-only code**, structurally outside the production controller's run lifecycle (the same relationship `modok-controller benchmark` already has to the rest of the controller) — never a runtime mode switch inside `orchestrator.py`/`execution.py`.

## Open Questions & Future Decisions

### Deferred

- The exact fixture-ticket set and count for M4F.0/M4F.3 (how many tickets, which defect classes) is an implementation-time decision for whoever builds this harness, not fixed by this LLD — the three-arm *design contract* (comparable tasks/model/budget/verification, per-arm metrics) is what this LLD commits to; the specific benchmark corpus is scoped when M4F.0's code is written.
- Whether a fourth arm (MODOK's context compiler with Arm-A-style unranked/naive file listing instead of LID-anchor resolution, re-orientation on) would further decompose "context curation value" from "re-orientation value" more cleanly than (B)-vs-(A) does today — noted as a possible refinement, not committed to, since three arms already answer the operator's stated question without it.

## References

- `docs/adr/0017-evidence-driven-ooda-execution.md`
- `docs/specs/ctrl-ooda-benchmark.md` (EARS specs for this LLD)
- `docs/llds/ctrl-ooda-decision.md` (the mechanism Arm C exercises)
- `docs/llds/ctrl-benchmark.md` (M4.6's existing benchmark-harness precedent, reused in spirit)
