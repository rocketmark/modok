# Controller: OODA Comparative Effectiveness Benchmark Specs

Specs for the M4F.0/M4F.3 three-arm benchmark harness. See `docs/specs/ctrl-benchmark.md` for the pre-existing M4.6 harness conventions this harness follows.

LLD: `docs/llds/ctrl-ooda-benchmark.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked/fake dependencies.
- **[Live]** — against a real oMLX worker and a real fixture repository.

---

## Three-arm construction and credibility (revised per independent review, round 2)

- [ ] **CTRL-BENCH-001** [U]: Given one corpus item, the harness shall construct three run configurations that resolve to the *same* `ResourceProfile`, the *same* pinned base revision, and the *same* model-invocation parameters (model identifier, temperature) — asserted by equality comparison across all three before any arm is dispatched; a mismatch shall abort the benchmark run for that item rather than proceed with an uncontrolled comparison.
- [ ] **CTRL-BENCH-002** [U]: Arm A's work packet shall contain no `ContextReference` derived from `compile_context` — only the ticket's objective, acceptance-criteria text, and verification-command statement — confirmed by asserting `packet.references == ()` while `packet.objective`/`packet.acceptance_criteria`/`packet.verification_commands` are non-empty and equal to Arm B/C's corresponding fields.
- [ ] **CTRL-BENCH-009** [U]: Arm A's `allowed_paths` shall equal the full worktree root scope (the same boundary `create_worktree`/`worktree_handle_for` already establish for any run), never a subset pre-filtered by LID-anchor resolution — confirmed by asserting Arm A's `allowed_paths` is not derived from `_allowed_paths_from(compile_context(...))`.
- [ ] **CTRL-BENCH-003** [U]: Arm B and Arm C shall build their work packets via the existing, unmodified `compile_context`/`pack_work_packet` path; only Arm C shall have `_handle_verification_failure_reorientation` invoked on a `VERIFYING` failure.
- [ ] **CTRL-BENCH-010** [U]: All three arms shall reuse `orchestrator._advance_run`/`run_executing_step`/`run_verifying_step` unmodified — confirmed by a structural check that no arm-specific branch exists inside those three functions; the only per-arm difference is the packet-construction function supplied to `run_executing_step`.

## Equivalent metrics computation (independent-review finding, round 2)

- [ ] **CTRL-BENCH-004** [U]: Verified-completion shall be computed identically across all three arms using `parse_junit_outcome`'s positive pass confirmation for the corpus item's specific targeted test — never a blanket suite-pass, and never a different or looser check for Arm A.
- [ ] **CTRL-BENCH-005** [U]: Context efficiency (tokens per verified completion) shall be computed from each arm's own `usage_events` reconciliation — never a self-reported or estimated count, for any arm.
- [ ] **CTRL-BENCH-006** [U]: The harness shall report all three arms' metrics together for every corpus item — never Arm C's metrics in isolation, and never an item omitted because its result was unfavorable to any arm.

## Corpus sequencing and composition (independent-review finding, round 2)

- [ ] **CTRL-BENCH-011** [U]: The benchmark corpus (item identities, count, composition) shall be fixed and recorded (e.g. written to a corpus manifest file) as part of M4F.0's own deliverable, before any M4F.2 code is merged — verified by a test asserting the corpus manifest's content hash is unchanged between its M4F.0 creation and its use in M4F.3.
- [ ] **CTRL-BENCH-012** [U]: The corpus shall include at least one controlled fixture (author-constructed, reproducible) and at least one real ticket drawn from an already-enrolled, fixture-gate-passed project — a corpus consisting of fixtures alone shall fail this check.

## Honest reporting (independent-review finding, round 2)

- [ ] **CTRL-BENCH-007** [U]: The harness's report shall not assert a numeric success threshold or claim M3.5/M3.7's evidence-ranking problem solved — reviewed structurally (the report template contains no such claim).
- [ ] **CTRL-BENCH-013** [U]: A corpus item where Arm A's result is equal to or better than Arm C's (by the shared verified-completion/efficiency metrics) shall appear in the report identically to a favorable item — no filtering, reordering, or omission based on directional outcome.
- [ ] **CTRL-BENCH-014** [U]: A corpus defect class with too few items to support a directional claim shall be reported as inconclusive for that class, not rounded into either direction.

## No production runtime coupling

- [ ] **CTRL-BENCH-008** [U]: `orchestrator.py`/`execution.py` shall contain no benchmark-mode flag or import introduced by this milestone — confirmed by a structural grep for any reference to the benchmark harness module from either file.
