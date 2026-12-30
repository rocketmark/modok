# MODOK Controller — Critical Invariants (MAPS Property Register, M0)

## Scope of this pass

This is a **Phase 1/2-level property-discovery register**, produced at the M0 architectural-review stage per the `maps` skill, scoped to "identify critical architectural invariants" as requested — not a full MAPS evidence-selection pass. No LLD or code exists yet for this plane (that is M1–M2 work), so the full property-register template's evidence-design, evidence-coverage, and structural-argument-discharge fields are not meaningful yet: there is nothing to design evidence against. Those fields are explicitly deferred below rather than filled with placeholder content, consistent with the Evolution Plan's own instruction to "defer proof integration as a runtime feature until M6" — this register identifies *what must hold*; designing and discharging evidence for each property is tracked as follow-on work once the owning LLD exists (M1–M2), with formal proof (LAPS) remaining an M6 concern as already agreed.

Each property below uses a trimmed field set adequate for architecture-level identification: Claim, Quantifiers, Property class, Authority/basis, Consequence if false, Downstream dependencies, Priority, and Disposition. Full evidence design is marked "deferred to owning LLD."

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
- **Disposition:** Candidate — architecture specified, no implementation yet.
- **Evidence design:** Deferred to the event-journal LLD (M1.0/M1.2). Will need at minimum a crash-injection test (kill the controller mid-consumption, verify no event is missed on restart) and a crash-injection test on the producer side (kill the diagnostic-plane poller between journal write and cursor advance).

### CTRL-PROP-002: Idempotent event consumption

- **Behavioral segment:** Event handoff
- **Claim:** Replaying any range of the event journal — including an already-processed range, including from a reset cursor — produces no more than one `candidate_events` row per admission key.
- **Quantifiers:** For any journal range, for any number of replays.
- **Property class:** Idempotency.
- **Authority:** SPECIFIED — basis: `docs/adr/0008`, `docs/adr/0003` (`UNIQUE` constraint).
- **Consequence if false:** Duplicate runs for the same authorized request.
- **Downstream dependencies:** CTRL-PROP-003.
- **Priority:** High.
- **Disposition:** Candidate.
- **Evidence design:** Deferred to M1.2's LLD. A direct, mechanically checkable claim once the schema exists — a property-based test replaying arbitrary journal windows against a fresh `candidate_events` table is a natural fit (`hypothesis`, already a dev dependency).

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
- **Downstream dependencies:** CTRL-PROP-005, CTRL-PROP-006.
- **Priority:** High.
- **Disposition:** Candidate.
- **Evidence design:** Deferred. A natural fit for a small explicit transition-table check plus property-based random-walk testing once the state machine is coded (M1.3).

### CTRL-PROP-005: Authorization is actor-attributed and revision-pinned

- **Behavioral segment:** Authorization gate
- **Claim:** A run reaches `AUTHORIZED` only with a recorded `authorizing_actor` distinct from `issue_author` unless self-authorization is explicitly policy-permitted, and only with `authorization_evidence` pinned to a specific issue-content revision.
- **Quantifiers:** For every run that reaches `AUTHORIZED`.
- **Property class:** Authorization / provenance invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009`.
- **Consequence if false:** Cannot distinguish "a maintainer approved this" from "the issue's author asked for it" after the fact — undermines the entire authorization record's audit value.
- **Downstream dependencies:** CTRL-PROP-006.
- **Priority:** High.
- **Disposition:** Candidate — self-authorization default policy value still open (see M0 review's flagged disagreements).
- **Evidence design:** Deferred to M1.1/M1.3's LLD.

### CTRL-PROP-006: Authorization revocation is checked before execution, not only at intake

- **Behavioral segment:** Authorization gate
- **Claim:** If the triggering label is absent when the `AUTHORIZED → EXECUTING` check runs, the run does not enter `EXECUTING`.
- **Quantifiers:** For every run, at the specific moment of that transition — not merely at `RECEIVED`.
- **Property class:** Authorization / safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009`.
- **Consequence if false:** A human revokes authorization (removes the label) and the controller executes anyway — a direct violation of "no execution without current human authorization."
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate — mid-flight revocation behavior (block-don't-abort) flagged as a judgment call needing explicit sign-off, see M0 review report.
- **Evidence design:** Deferred to M2 (worktree/execution LLD), since this check sits right at the capability-execution boundary.

### CTRL-PROP-007: External side effects are not duplicated across retry/crash

- **Behavioral segment:** GitHub Reporter
- **Claim:** No GitHub comment or PR is created twice for the same `(run_id, milestone)` under any single retry, restart, or crash-after-send scenario.
- **Quantifiers:** For every `(run_id, milestone)` pair, across any number of retries or restarts.
- **Property class:** Idempotency / external side-effect invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0010`.
- **Consequence if false:** A human-facing GitHub issue fills with duplicate status comments or duplicate PRs — the most visible possible failure to the actual human in the loop.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate.
- **Evidence design:** Deferred to M1.5's LLD. Will need a crash-after-send injection test (simulate the API call succeeding but the process dying before local commit) — this is the specific scenario the reconciliation-before-retry mechanism exists for, and the one most worth a dedicated test.

### CTRL-PROP-008: Bounded local inference concurrency

- **Behavioral segment:** Resource governance
- **Claim:** The controller never issues more than one in-flight `llm-complete` (oMLX) call, regardless of how many runs are simultaneously `EXECUTING`.
- **Quantifiers:** At every instant, across all concurrently executing runs.
- **Property class:** Resource isolation invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0006`, `docs/adr/0011`.
- **Consequence if false:** Unbounded memory pressure on a 24 GB shared machine; unmeasured, unpredictable latency; potential OOM affecting the diagnostic plane too.
- **Downstream dependencies:** none.
- **Priority:** Medium (enforced structurally by the lease mechanism — CTRL-PROP-003/004's machinery — rather than needing independent new logic, which lowers its marginal risk).
- **Disposition:** Candidate.
- **Evidence design:** Deferred to M4's worker-adapter LLD; a concurrency-stress test is the natural check once a real worker adapter exists.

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
- **Evidence design:** A regression-suite re-run gate, triggered whenever controller-adjacent code touches `src/modok/` (the journal writer specifically) — deferred to M1.2's LLD, but the mechanism (just "run the existing suite") already exists.

## Residual note

These nine properties are the ones the PR review specifically asked to be identified (event durability, authorization ×2, idempotency ×2, state transitions, resource isolation, external side-effect reconciliation, plus the cross-cutting isolation property tying back to ADR-0001). They are not claimed to be exhaustive — a fuller property-discovery pass belongs with each owning LLD once M1/M2 code exists, per standard MAPS/LID integration (MAPS runs "after a LID map or equivalent understanding exists").
