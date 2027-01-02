# Controller: OODA Decision/Outcome Ledger and Contradiction-Triggered Re-orientation Specs

Specs for `modok_controller.failure_analysis` (new) and `modok_controller.execution`'s new `_handle_verification_failure_reorientation` (M4F.1/M4F.2). See `docs/specs/ctrl-run-ledger.md`'s "OODA decision ledger (M4F)" section (to be added alongside this phase's implementation) for the `ooda_decisions` schema/functions these rely on.

LLD: `docs/llds/ctrl-ooda-decision.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked/fake dependencies.
- **[C]** — SQLite-backed, against a real temporary `ooda_decisions`/`context_retrievals` table.
- **[Live]** — against a real oMLX worker and a real fixture repository.

---

## `find_deepest_failure_location` — pure function (CTRL-PROP-028)

- [ ] **CTRL-DECIDE-001** [U]: Given real pytest stdout containing a target test's FAILURES block with N ≥ 1 intermediate `<path>:<line>: in <funcname>` frames followed by one `<path>:<line>: <ExceptionType>` frame, shall return the last frame's `<path>:<line>`.
- [ ] **CTRL-DECIDE-002** [U]: Given stdout where the target node ID's FAILURES block is absent entirely, shall return `None`.
- [ ] **CTRL-DECIDE-003** [U]: Given stdout where the target's FAILURES block was truncated before any `<path>:<line>: ` line appears, shall return `None` — never a guess.
- [ ] **CTRL-DECIDE-004** [U]: Given stdout with multiple failing tests, shall only consider the block belonging to `target_node_id`.
- [ ] **CTRL-DECIDE-005** [U]: Given a target whose only failing frame is its own call site, shall return that frame — caller decides what "nothing new" means, not this function.
- [ ] **CTRL-DECIDE-006** [U]: Shall perform no file I/O, no `eval`, construct no shell command.

## `parse_junit_outcome` — positive pass/fail/error/skip/absent identification (independent-review finding, round 2)

- [ ] **CTRL-DECIDE-025** [U]: Given a real `--junitxml` report containing a bare, childless `<testcase>` element for `target_node_id`, shall return `outcome="passed"`.
- [ ] **CTRL-DECIDE-026** [U]: Given a report where `target_node_id`'s `<testcase>` has a `<failure>` child, shall return `outcome="failed"`.
- [ ] **CTRL-DECIDE-027** [U]: Given a report where `target_node_id`'s `<testcase>` has a `<skipped>` child (`type="pytest.skip"` or `type="pytest.xfail"`), shall return `outcome="skipped"` — never `"passed"`, even though the process exit reflects no failure.
- [ ] **CTRL-DECIDE-028** [U]: Given a report where `target_node_id`'s `<testcase>` has an `<error>` child, shall return `outcome="error"`.
- [ ] **CTRL-DECIDE-029** [U]: Given a report containing **no** `<testcase>` element matching `target_node_id` at all — including a report reduced to a single synthetic module-named `<testcase>` with an `<error>` child from a collection failure in an unrelated file — shall return `outcome="absent"`, **never** `"passed"`. This is the empirically-confirmed case: a real probe showed a collection error in one file producing `!!!! Interrupted: 1 error during collection !!!!` and suppressing every other file's test results from that invocation's report entirely.
- [ ] **CTRL-DECIDE-030** [U]: Shall perform no file I/O beyond parsing the XML string already passed to it; malformed/non-XML input shall raise a well-typed exception, never silently return `"passed"`.

## `_handle_verification_failure_reorientation` — classification and retrieval (CTRL-PROP-028, CTRL-PROP-029)

- [ ] **CTRL-DECIDE-007** [U]: Shall call `check_retrieval_limits_fn` first; when refused, shall record `classification="verification_failed_within_compiled_context"` without calling `find_deepest_failure_location` or attempting retrieval.
- [ ] **CTRL-DECIDE-008** [U]: When the parsed candidate resolves `outcome="duplicate"`, shall record `classification="verification_failed_within_compiled_context"`.
- [ ] **CTRL-DECIDE-009** [C]: When the parsed candidate resolves `outcome="rejected"`, shall record `classification="evidence_outside_authorized_scope"` (**not** `verification_failed_within_compiled_context` — revised per independent review), shall record the attempt in `context_retrievals` with `outcome="rejected"`, and shall **not** add the candidate to `allowed_paths`/`packing_context.references` under any circumstance. The run's `state` shall be unchanged by this classification alone (no automatic `BLOCKED` transition).
- [ ] **CTRL-DECIDE-010** [C]: When the candidate resolves `outcome="resolved"` for a genuinely new, non-duplicate reference, shall, within **one SQLite transaction**: insert a new `context_retrievals` row (`outcome="resolved"`), increment `context_retrieval_count`, and insert the `ooda_decisions` row with `classification="evidence_beyond_compiled_context"` and `incorporated_retrieval_id` set to the new `context_retrievals.id` — all three writes commit together or none do (asserted by injecting a failure between the second and third write and confirming none of the three persists).
- [ ] **CTRL-DECIDE-011** [C]: A crafted/adversarial stdout string containing a path-escape attempt that `find_deepest_failure_location` successfully parses shall still be rejected by the existing path-containment check — `allowed_paths` and the run's authorized worktree boundary unchanged after the attempt.
- [ ] **CTRL-DECIDE-012** [U]: `allowed_paths`, as passed to `apply_patch` on the attempt *after* a `CTRL-DECIDE-010` retrieval, shall be unchanged from the value computed for the attempt before it.

## Replay safety and identity (CTRL-PROP-030, revised per independent review)

- [ ] **CTRL-DECIDE-031** [C]: `ooda_decisions` shall enforce `UNIQUE (run_id, run_retry_count, run_context_retrieval_count)`; inserting a second row for an already-recorded `(run_id, run_retry_count, run_context_retrieval_count)` triple via `INSERT OR IGNORE` shall leave the table unchanged (no error, no duplicate row).
- [ ] **CTRL-DECIDE-032** [C]: A simulated crash *before* the transaction in `CTRL-DECIDE-010` begins (no writes attempted), followed by a fresh `_advance_run` cycle that re-runs `run_verifying_step` and re-derives the same decision against the same (unchanged) counter pair, shall insert exactly one row for that pair — never zero, never two.
- [ ] **CTRL-DECIDE-033** [C]: A simulated crash *between* the `context_retrievals` insert/counter increment and the `ooda_decisions` insert within `CTRL-DECIDE-010`'s transaction shall, after rollback (SQLite's own atomicity), leave **none** of the three writes committed — confirmed by asserting `context_retrievals`, the counter, and `ooda_decisions` are all unchanged from their pre-attempt values.
- [ ] **CTRL-DECIDE-034** [C]: After a `CTRL-DECIDE-010` retrieval's transaction commits, a restart that re-runs verification and re-derives a decision against the *same* target shall find the retrieved reference already present via `resolve_retrieval_request_fn` (now returning `duplicate`), and shall record a **new**, correctly distinct row at the advanced counter pair with `classification="verification_failed_within_compiled_context"` — never re-classifying the already-committed row as new evidence a second time, and never refusing to insert this genuinely new row.
- [ ] **CTRL-DECIDE-035** [U]: A worker redispatch following any of the above shall consume M4G's existing `reserve_pending_usage`/`usage_events` accounting path unmodified — no new reservation or reconciliation logic is exercised by this module.

## `target_criterion_verified`/`unresolved` via positive junit confirmation (CTRL-PROP-028, CTRL-PROP-032)

- [ ] **CTRL-DECIDE-013** [U]: Given `parse_junit_outcome(..., target_node_id) == "passed"` for the attempt's own `--junitxml` report and the winning diff touches neither the targeted test's own file nor `conftest.py`/`pytest.ini`/`setup.cfg`/`pyproject.toml`, shall record `classification="target_criterion_verified"`, `verification_basis_modified=0`.
- [ ] **CTRL-DECIDE-014** [U]: Given the same `"passed"` outcome, but the winning diff touches the targeted test's own file, shall record `classification="target_criterion_unresolved"`, `verification_basis_modified=1` — never `target_criterion_verified`.
- [ ] **CTRL-DECIDE-015** [U]: Given the same `"passed"` outcome, but the winning diff touches a recognized pytest-config file, shall record `classification="target_criterion_unresolved"`, `verification_basis_modified=1`.
- [ ] **CTRL-DECIDE-016** [U]: Given `parse_junit_outcome(...) in ("skipped", "error", "absent")` for the attempt's own report, shall record `classification="target_criterion_unresolved"` — **never** `target_criterion_verified`, regardless of the process's own exit code or the suite-level pass count.
- [ ] **CTRL-DECIDE-036** [U]: Given a report where the target's own file's collection aborted the entire run (`parse_junit_outcome(...) == "absent"` because no `<testcase>` for it exists anywhere in the report, including when a different file's collection error suppressed it), shall record `classification="target_criterion_unresolved"` with a `basis` string naming the collection failure — never silently treated as an unrelated failure or a pass.

## `verification_fingerprint` and `repeated_unproductive` (CTRL-PROP-028, CTRL-PROP-034, revised per independent review)

- [ ] **CTRL-DECIDE-017** [C]: Given a sequence of `ooda_decisions` rows for one run where the trailing run of consecutive rows sharing the same `target_ref`, `incorporated_retrieval_id IS NULL`, **and identical `verification_fingerprint`** reaches `profile.max_repeated_identical_retrievals`, the next such row shall be recorded `classification="repeated_unproductive"`.
- [ ] **CTRL-DECIDE-018** [C]: A row with `incorporated_retrieval_id` set shall reset the trailing-run count to zero.
- [ ] **CTRL-DECIDE-037** [C]: A row whose `verification_fingerprint` **differs** from the immediately preceding row against the same target — e.g. a different failing-node-ID set, or the same set but a different deepest-frame line — shall reset the trailing-run count to zero, **even when `incorporated_retrieval_id` is `NULL` on both rows** (no retrieval occurred) — confirmed by a fixture where consecutive attempts eliminate one previously-failing test each time with no retrieval between them, asserting the trailing count never advances past zero.
- [ ] **CTRL-DECIDE-019** [U]: Recording `classification="repeated_unproductive"` shall not itself call `block_run`, raise, or change `state`.

## Demonstrable incorporation

- [ ] **CTRL-DECIDE-020** [C]: After a `CTRL-DECIDE-010`-style retrieval, the next attempt's `packing_context.references` shall include a reference matching the retrieved candidate's path.
- [ ] **CTRL-DECIDE-021** [Live]: Against a real fixture, the rendered worker prompt for the resumed attempt shall contain the retrieved file's excerpt text.

## No model-confidence input (CTRL-PROP-031)

- [ ] **CTRL-DECIDE-024** [U]: A `PatchProposal` field shaped like a confidence/certainty score shall have no effect on any classification in this module — structural review confirming no such field is ever read.
