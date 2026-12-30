# MODOK Controller — Critical Invariants (MAPS Property Register, M0)

## Scope of this pass

This is a **Phase 1/2-level property-discovery register**, produced at the M0 architectural-review stage per the `maps` skill, scoped to "identify critical architectural invariants" as requested — not a full MAPS evidence-selection pass. No LLD or code exists yet for this plane (that is M1–M2 work), so the full property-register template's evidence-coverage and structural-argument-discharge fields are not meaningful yet: there is nothing to discharge evidence against. Those fields are correctly empty below.

**Clarified on third review round — this is not the same thing as deferring to M6.** "Defer proof integration as a runtime feature until M6" (the Evolution Plan's own language, and this project's existing MAPS/LAPS integration convention) refers specifically to **formal proof** — LAPS, building a proof-checker into the pipeline as a verification capability. It does not mean the critical invariants below go unverified until M6. **Evidence design for each property below is required in its owning LLD, before that milestone's implementation — not deferred.** Concretely: CTRL-PROP-001/002's evidence design belongs in M1.2a/M1.2b's LLD, written before that code; CTRL-PROP-003/004 in M1.3's LLD; CTRL-PROP-005/006/010 in M1.1/M1.3's LLD; CTRL-PROP-007 in M1.5's LLD; CTRL-PROP-008 in M4's LLD; CTRL-PROP-009 holds trivially today and becomes a regression gate once M1.2a lands. None of this is testing deferred to M6 — it is ordinary tests-first LID discipline (HLD → LLD → EARS → tests → code), applied to properties MAPS identified as safety-critical rather than left implicit. M6 is only about whether a *formal, mechanically-checked proof* is eventually built for any of these — a strictly higher bar than the test-based evidence this register requires at each owning milestone.

Each property below uses a trimmed field set adequate for architecture-level identification: Claim, Quantifiers, Property class, Authority/basis, Consequence if false, Downstream dependencies, Priority, and Disposition. "Evidence design" below names where and when (not "whether," and not "eventually at M6") each property's test-based evidence gets designed.

## Register

### CTRL-PROP-001: Event durability

- **Behavioral segment:** Event handoff (diagnostic plane → controller)
- **Claim:** No candidate-triggering GitHub event is permanently lost between diagnostic-plane ingestion and controller consumption, across any single crash of either plane.
- **Quantifiers:** For every ingested event matching the trigger condition, across any sequence of crashes/restarts of either process.
- **Property class:** Durability / no-loss invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0008-durable-event-journal.md`.
- **Consequence if false:** A human adds the trigger label; nothing ever happens; no error is visible anywhere. The most dangerous failure mode in this system — silent non-execution looks identical to "nothing to do."
- **Downstream dependencies:** CTRL-PROP-002, CTRL-PROP-003.
- **Priority:** High.
- **Disposition:** Candidate — architecture specified, no implementation yet. Evidence design required at M1.2a's LLD, before M1.2a's code.
- **Evidence design:** Required at the event-journal LLD (M1.2a), written before that milestone's implementation. Will need at minimum a crash-injection test (kill the controller mid-consumption, verify no event is missed on restart) and a crash-injection test on the producer side (kill the diagnostic-plane poller between journal write and cursor advance), plus explicit coverage of the three `events --since-cursor` outcomes from ADR-0008 (normal, `gap_detected`, `invalid_cursor`).

### CTRL-PROP-002: Idempotent event consumption

- **Behavioral segment:** Event handoff
- **Claim:** Replaying any range of the event journal — including an already-processed range, including from a reset cursor — produces no more than one `candidate_events` row per admission key.
- **Quantifiers:** For any journal range, for any number of replays.
- **Property class:** Idempotency.
- **Authority:** SPECIFIED — basis: `docs/adr/0008`, `docs/adr/0003` (`UNIQUE` constraint).
- **Consequence if false:** Duplicate runs for the same authorized request.
- **Downstream dependencies:** CTRL-PROP-003.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.2b's LLD, before M1.2b's code.
- **Evidence design:** Required at M1.2b's LLD. A direct, mechanically checkable claim once the schema exists — a property-based test replaying arbitrary journal windows against a fresh `candidate_events` table is a natural fit (`hypothesis`, already a dev dependency).

### CTRL-PROP-003: At-most-one authorized run per admission key

- **Behavioral segment:** Run ledger
- **Claim:** For any admission key, at most one run ever reaches `AUTHORIZED`.
- **Quantifiers:** For every admission key, for the lifetime of the run ledger.
- **Property class:** Idempotency / state invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0003`, `docs/adr/0004`.
- **Consequence if false:** Two conflicting executions against the same issue/revision — e.g., two draft PRs for one authorized request.
- **Downstream dependencies:** All execution-phase properties.
- **Priority:** High.
- **Disposition:** Candidate.
- **Evidence design:** Deferred to M1.3's LLD.

### CTRL-PROP-004: State-machine transition validity

- **Behavioral segment:** Run ledger
- **Claim:** A run's state only ever transitions along an edge defined in the state diagram (`MODOK-Evolution-Plan.md` §4); no run occupies two terminal states; `EXECUTING` is never entered without a recorded `AUTHORIZED` transition carrying non-null authorization evidence.
- **Quantifiers:** For every run, for every transition.
- **Property class:** State-machine / safety invariant.
- **Authority:** SPECIFIED — basis: Evolution Plan §4, `docs/adr/0009`.
- **Consequence if false:** Work executes without a recorded authorization — the central safety property of the whole plane.
- **Downstream dependencies:** CTRL-PROP-005, CTRL-PROP-006, CTRL-PROP-010.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.3's LLD.
- **Evidence design:** Required at M1.3's LLD. A natural fit for a small explicit transition-table check plus property-based random-walk testing once the state machine is coded.

### CTRL-PROP-005: Authorization requires a human operator, never a non-human actor

- **Behavioral segment:** Authorization gate
- **Claim:** A run reaches `AUTHORIZED` only with a recorded `authorizing_actor` that (a) is classified as human (via GitHub actor-type metadata, never assumed) and (b) is on the approved-operator allowlist, and only with `authorization_evidence` pinned to a specific issue-content hash. `issue_author` and `authorizing_actor` are recorded as distinct fields regardless of whether they happen to be the same person.
- **Quantifiers:** For every run that reaches `AUTHORIZED`, including every non-human actor type (bot, GitHub App, service account) regardless of allowlist membership.
- **Property class:** Authorization / provenance invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (finalized third review round).
- **Consequence if false:** Either cannot distinguish "a maintainer approved this" from "the issue's author asked for it" after the fact, or — more seriously — an agent/bot/service identity authorizes its own execution, which is the specific failure this property exists to rule out unconditionally.
- **Downstream dependencies:** CTRL-PROP-006, CTRL-PROP-010.
- **Priority:** High.
- **Disposition:** Candidate — resolved on third review round (self-authorization permitted only for human operators; no non-human actor ever qualifies). Evidence design required at M1.1/M1.3's LLD.
- **Evidence design:** Required at M1.1/M1.3's LLD. Must include a specific adversarial case: an actor that is the issue's author, is on the allowlist by name, but is typed as a bot/App — must still fail the check.

### CTRL-PROP-006: Authorization revocation blocks at the next safe boundary and requires fresh re-authorization

- **Behavioral segment:** Authorization gate
- **Claim:** If the triggering label is absent when the `AUTHORIZED → EXECUTING` check runs, the run does not enter `EXECUTING`. If revocation is detected during `EXECUTING`/`VERIFYING`, no new capability/worker call or external side effect is initiated after detection, the worktree is preserved unmodified, and the run transitions to `BLOCKED`; resuming requires a genuinely new authorizing event (re-evaluated against current content), never a reuse of the original.
- **Quantifiers:** For every run, at every capability/worker-call boundary during `EXECUTING`/`VERIFYING` — not merely at phase transitions — and for every subsequent attempt to resume a revoked run.
- **Property class:** Authorization / safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (finalized third review round: block-at-next-safe-boundary).
- **Consequence if false:** A human revokes authorization and the controller either executes anyway, or silently resumes on the stale original authorization once the label is briefly re-added — both are "no execution without *current* human authorization" violations.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate — resolved on third review round. Evidence design required at M2's (worktree/execution) LLD, since this check sits at the capability-execution boundary.
- **Evidence design:** Required at M2's LLD. Must include: revocation mid-call does not start a new call; the worktree is bit-for-bit unchanged after a revoked run is inspected; resuming after revocation re-runs the full authorization check rather than trusting a cached "was authorized" flag.

### CTRL-PROP-010: Material issue-content change invalidates authorization

- **Behavioral segment:** Authorization gate
- **Claim:** At the `AUTHORIZED → EXECUTING` check, if the issue's current content hash does not match `authorization_evidence`'s pinned hash — for any reason, including the original revision being unreconstructable (API failure, deletion) — the run does not execute against either the stale pinned content or the new content. It transitions to `BLOCKED: stale authorization` and requires a fresh authorizing event, evaluated against current content.
- **Quantifiers:** For every run, at the `AUTHORIZED → EXECUTING` check, for any content hash mismatch including an unreconstructable comparison.
- **Property class:** Authorization / safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (added third review round).
- **Consequence if false:** Work executes against a request that was never actually authorized in its current form — e.g., an issue's scope was edited after a maintainer approved the original text, and the controller proceeds on the (now-different) authorized understanding, or silently on the new unauthorized one.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.3's LLD.
- **Evidence design:** Required at M1.3's LLD. Must include: a whitespace-only edit still fails the hash comparison and still blocks (no materiality judgment is performed); a GitHub API failure during the comparison blocks exactly like a confirmed mismatch, not like a confirmed match.

### CTRL-PROP-007: External side effects are not duplicated across retry/crash, and an uncertain check never permits a write

- **Behavioral segment:** GitHub Reporter
- **Claim:** No GitHub comment or PR is created twice for the same `(run_id, milestone)` under any single retry, restart, or crash-after-send scenario. A write is attempted only when its preceding reconciliation check resolves to exactly `NOT_FOUND`; any `UNCERTAIN` result (including a partial/ambiguous marker match, not only a hard API failure) blocks the write unconditionally rather than defaulting to either proceed-and-risk-duplication or skip-and-risk-silent-loss.
- **Quantifiers:** For every `(run_id, milestone)` pair, across any number of retries or restarts, and for every reconciliation check outcome including ambiguous ones.
- **Property class:** Idempotency / external side-effect invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0010` (finalized third review round: the three-outcome `FOUND`/`NOT_FOUND`/`UNCERTAIN` check).
- **Consequence if false:** A human-facing GitHub issue fills with duplicate status comments or duplicate PRs — the most visible possible failure to the actual human in the loop — or, if the uncertain-outcome handling is wrong, a missed publication is silently never retried.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.5's LLD.
- **Evidence design:** Required at M1.5's LLD. Will need: a crash-after-send injection test (simulate the API call succeeding but the process dying before local commit); a partial/ambiguous-marker test (a comment exists with a truncated or edited marker — must resolve `UNCERTAIN`, never `FOUND` or `NOT_FOUND`); a bounded-retry test confirming the write is never attempted while any check attempt is outstanding or unresolved.

### CTRL-PROP-008: Bounded local inference concurrency

- **Behavioral segment:** Resource governance
- **Claim:** The controller never issues more than one in-flight `llm-complete` (oMLX) call, regardless of how many runs are simultaneously `EXECUTING`.
- **Quantifiers:** At every instant, across all concurrently executing runs.
- **Property class:** Resource isolation invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0006`, `docs/adr/0011`.
- **Consequence if false:** Unbounded memory pressure on a 24 GB shared machine; unmeasured, unpredictable latency; potential OOM affecting the diagnostic plane too.
- **Downstream dependencies:** none.
- **Priority:** Medium (enforced structurally by the lease mechanism — CTRL-PROP-003/004's machinery — rather than needing independent new logic, which lowers its marginal risk).
- **Disposition:** Candidate. Evidence design required at M4's worker-adapter LLD.
- **Evidence design:** Required at M4's LLD; a concurrency-stress test is the natural check once a real worker adapter exists.

### CTRL-PROP-009: Diagnostic-plane independence from the controller

- **Behavioral segment:** Cross-cutting (plane separation)
- **Claim:** Disabling, crashing, or never starting the controller process produces no change in the diagnostic plane's existing test-suite results or standing-query behavior.
- **Quantifiers:** For every diagnostic-plane test and every standing-query scenario, with the controller in any state (absent, crashed, running).
- **Property class:** Isolation / independence invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0001`.
- **Consequence if false:** The entire premise of plane separation (this review's central decision) is false in practice, regardless of what the documents say.
- **Downstream dependencies:** all properties above, transitively — this is the property that makes the others "safe to get wrong" in the sense that even a broken controller can't take the diagnostic plane down with it.
- **Priority:** High.
- **Disposition:** Candidate. This is the one property that's partially checkable *today*, with zero new code: rerunning the existing 1317-test diagnostic-plane suite with the (not-yet-existent) controller simply absent trivially holds by construction right now. It becomes a real regression check once the controller exists and could theoretically be made to interfere (e.g. via the new event-journal writer added to `src/modok/` by ADR-0008).
- **Evidence design:** A regression-suite re-run gate, triggered whenever controller-adjacent code touches `src/modok/` (the journal writer specifically) — required at M1.2a's LLD (the mechanism, "run the existing suite," already exists; what M1.2a's LLD must add is the trigger wiring).

## Residual note

These ten properties are the ones the PR review specifically asked to be identified (event durability, authorization — now three: actor/human-only, revocation, staleness — idempotency ×2, state transitions, resource isolation, external side-effect reconciliation, plus the cross-cutting isolation property tying back to ADR-0001). They are not claimed to be exhaustive — a fuller property-discovery pass belongs with each owning LLD once M1/M2 code exists, per standard MAPS/LID integration (MAPS runs "after a LID map or equivalent understanding exists"). Per the M0 review's third round: evidence design for every property above is required in its named owning LLD, before that milestone's code is written — this is ordinary tests-first LID sequencing applied to MAPS-identified invariants, not something deferred to M6 (which concerns only whether a formal LAPS proof is later built for any of these, a separate and higher bar).
