# Controller: OODA Comparative Effectiveness Benchmark Specs

Specs for the M4F.0/M4F.3 three-arm benchmark harness. See `docs/specs/ctrl-benchmark.md` for the pre-existing M4.6 harness conventions (hostname/platform self-reporting, real-vs-mocked discipline) this harness follows.

LLD: `docs/llds/ctrl-ooda-benchmark.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked/fake dependencies.
- **[Live]** — against a real oMLX worker and a real fixture repository.

---

## Three-arm construction (CTRL-PROP-028, operator refinement "comparative effectiveness")

- [ ] **CTRL-BENCH-001** [U]: Given one fixture ticket, the harness shall construct three run configurations (Arm A/B/C per the LLD table) that resolve to the *same* `ResourceProfile` values (repair attempts, wall-clock, token budget) and the *same* verification command (`pytest`, full suite) — asserted by comparing each arm's resolved `ResourceProfile` object for equality before any arm is dispatched.
- [ ] **CTRL-BENCH-002** [U]: Arm A's work packet shall contain no `ContextReference` derived from LID-anchor resolution (`compile_context`) — only the ticket's objective text and the names of the existing `read_file`/`text_search`/`git_diff` capabilities, confirmed by asserting `packet.references == ()` for Arm A specifically.
- [ ] **CTRL-BENCH-003** [U]: Arm B and Arm C shall build their work packets via the existing, unmodified `compile_context`/`pack_work_packet` path; Arm C alone shall have `_handle_verification_failure_reorientation` invoked on a `VERIFYING` failure — Arm B's `VERIFYING` failure handling shall be byte-for-byte the pre-M4F code path (confirmed by a test asserting Arm B's behavior is unchanged when M4F.2's module is not imported in that arm's run).

## Metrics computation (CTRL-PROP-028)

- [ ] **CTRL-BENCH-004** [U]: Given a completed arm's run data, the harness shall compute verified-completion (full-suite pass **and** the specific targeted test's node ID confirmed passing — never a blanket suite-pass alone) identically across all three arms, using the same node-ID-identity check `CTRL-DECIDE-013`/`CTRL-DECIDE-016` already define for arms B/C, and an equivalent direct check (no `ooda_decisions` table populated for Arm A) for arm A.
- [ ] **CTRL-BENCH-005** [U]: Context efficiency (tokens per verified completion) shall be computed from each arm's own `usage_events` reconciliation (M4G, unmodified) — never from a self-reported or estimated token count.
- [ ] **CTRL-BENCH-006** [U]: The harness shall report all three arms' metrics together in one comparison output — never Arm C's metrics in isolation — so a reader can see (B)-vs-(A) and (C)-vs-(B) and (C)-vs-(A) side by side, per the LLD's explicit three-comparison design.

## Non-overclaiming (operator refinement "context intelligence remains outstanding")

- [ ] **CTRL-BENCH-007** [U]: The harness's own generated report shall not include language asserting M3.5/M3.7's evidence-ranking problem is solved, or that a specific numeric threshold constitutes "success" — reviewed structurally (the report template contains no such claim) rather than left to prose discipline alone.

## No production runtime coupling

- [ ] **CTRL-BENCH-008** [U]: `orchestrator.py`/`execution.py` shall contain no benchmark-mode flag, conditional, or import introduced by this milestone — confirmed by a structural grep for any reference to the benchmark harness module from either file, mirroring the existing `CTRL-PROP-016`-style closed-dispatch verification method.
