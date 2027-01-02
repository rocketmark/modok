# Controller: OODA Decision/Outcome Ledger and Contradiction-Triggered Re-orientation Specs

Specs for `modok_controller.failure_analysis` (new) and `modok_controller.execution`'s new `_handle_verification_failure_reorientation` (M4F.1/M4F.2). See `docs/specs/ctrl-run-ledger.md`'s "OODA decision ledger (M4F)" section (to be added alongside this phase's implementation) for the `ooda_decisions` schema/functions these rely on.

LLD: `docs/llds/ctrl-ooda-decision.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked/fake dependencies (same DI convention as `ctrl-context-retrieval.md`/`ctrl-resource-guard.md`).
- **[C]** — SQLite-backed, against a real temporary `ooda_decisions`/`context_retrievals` table.
- **[Live]** — against a real oMLX worker and a real fixture repository, same evidentiary split M4C/M4G established.

---

## `find_deepest_failure_location` — pure function (CTRL-PROP-028)

- [ ] **CTRL-DECIDE-001** [U]: Given real pytest stdout (captured from an actual run, not a hand-written fake) containing a target test's FAILURES block with N ≥ 1 intermediate `<path>:<line>: in <funcname>` frames followed by one `<path>:<line>: <ExceptionType>` frame, `find_deepest_failure_location` shall return the `<path>:<line>` of that last frame — never an intermediate frame, never the test's own call-site line.
- [ ] **CTRL-DECIDE-002** [U]: Given stdout where the target node ID's FAILURES block is absent entirely (truncated before it, or the test did not fail), `find_deepest_failure_location` shall return `None`.
- [ ] **CTRL-DECIDE-003** [U]: Given stdout where the target node ID appears in `short test summary info` but its own FAILURES block was truncated before any `<path>:<line>: ` line appears, `find_deepest_failure_location` shall return `None` — never a guess from a partial block.
- [ ] **CTRL-DECIDE-004** [U]: Given stdout with multiple failing tests' FAILURES blocks, `find_deepest_failure_location(stdout, target_node_id)` shall only consider the block belonging to `target_node_id` — a different, unrelated failing test's deepest frame shall never be returned.
- [ ] **CTRL-DECIDE-005** [U]: Given a target test whose only failing frame is its own call site (e.g. a bare `assert False` with no deeper call), `find_deepest_failure_location` shall return that frame (the test's own file) — the caller (`_handle_verification_failure_reorientation`) is responsible for recognizing a same-file result as "nothing new," not this function.
- [ ] **CTRL-DECIDE-006** [U]: `find_deepest_failure_location` shall perform no file I/O, no `eval`, and construct no shell command — it operates only on the string already passed to it.

## `_handle_verification_failure_reorientation` — classification and retrieval (CTRL-PROP-028, CTRL-PROP-029)

- [ ] **CTRL-DECIDE-007** [U]: Shall call `check_retrieval_limits_fn` first; when it returns `allowed=False`, shall record an `ooda_decisions` row with `classification="verification_failed_within_compiled_context"` and `incorporated_retrieval_id=NULL` without calling `find_deepest_failure_location` or attempting any retrieval — this mechanism never operates outside M4C/M4G's existing bounds.
- [ ] **CTRL-DECIDE-008** [U]: When `find_deepest_failure_location` returns a path already present in `packing_context.references` (confirmed via `resolve_retrieval_request_fn` returning `outcome="duplicate"`), shall record `classification="verification_failed_within_compiled_context"` — never `evidence_beyond_compiled_context` for a reference already in context.
- [ ] **CTRL-DECIDE-009** [U]: When `resolve_retrieval_request_fn` returns `outcome="rejected"` (path escapes the authorized worktree) for the parsed candidate, shall record `classification="verification_failed_within_compiled_context"`, shall record the attempt in `context_retrievals` with `outcome="rejected"` exactly as `_handle_needs_more_context` already does for a rejected request, and shall **not** add the candidate to `allowed_paths` or `packing_context.references` under any circumstance.
- [ ] **CTRL-DECIDE-010** [C]: When `resolve_retrieval_request_fn` returns `outcome="resolved"` for a genuinely new, non-duplicate candidate, shall record a new `context_retrievals` row (`outcome="resolved"`), increment `context_retrieval_count` via the existing `increment_context_retrieval_count_fn`, record `classification="evidence_beyond_compiled_context"` with `incorporated_retrieval_id` set to that new `context_retrievals.id`, and return a `StepResult(outcome="retry", counts_as_repair_attempt=False)` — identical accounting treatment to an ordinary M4C worker-requested retrieval.
- [ ] **CTRL-DECIDE-011** [C]: A crafted/adversarial stdout string containing a path-escape attempt (e.g. `"../../outside.py:1: FakeError"`) that `find_deepest_failure_location` successfully parses shall still be rejected by `resolve_retrieval_request_fn`'s existing path-containment check — `allowed_paths` and the run's authorized worktree boundary shall be unchanged after the attempt (CTRL-PROP-029).
- [ ] **CTRL-DECIDE-012** [U]: `allowed_paths`, as passed to `apply_patch` on the *next* `EXECUTING` attempt after a `CTRL-DECIDE-010` retrieval, shall be unchanged from the value computed for the attempt *before* the retrieval — confirming `_allowed_paths_from(compiled)`'s existing pre-retrieval computation (`execution.py:257`) is never recomputed to include a retrieved reference.

## `target_criterion_verified` and `verification_basis_modified` (CTRL-PROP-028, CTRL-PROP-032)

- [ ] **CTRL-DECIDE-013** [U]: Given a real full-suite verification run in which the specific targeted test's node ID transitions from `FAILED` to passing (absent from the next run's failure list, present and passing in its collected results) and the winning patch's diff touches neither the targeted test's own file nor any of `conftest.py`/`pytest.ini`/`setup.cfg`/`pyproject.toml`, shall record `classification="target_criterion_verified"`, `verification_basis_modified=0`.
- [ ] **CTRL-DECIDE-014** [U]: Given the same transition as `CTRL-DECIDE-013`, but the winning patch's diff touches the targeted test's own file, shall record `classification="target_criterion_unresolved"`, `verification_basis_modified=1` — **never** `target_criterion_verified`, regardless of the test's own pass/fail outcome.
- [ ] **CTRL-DECIDE-015** [U]: Given the same transition as `CTRL-DECIDE-013`, but the winning patch's diff touches `conftest.py` (anywhere in the worktree), `pytest.ini`, `setup.cfg`, or `pyproject.toml`, shall record `classification="target_criterion_unresolved"`, `verification_basis_modified=1`.
- [ ] **CTRL-DECIDE-016** [U]: Given a verification run where the full suite passes (`pytest` exit code 0) but the specific targeted test's node ID was never collected (deselected, skipped, or `xfail`-marked) in that run's own output, shall record `classification="target_criterion_unresolved"` — never `target_criterion_verified` from a blanket suite-level pass alone.

## `repeated_unproductive` (CTRL-PROP-028)

- [ ] **CTRL-DECIDE-017** [C]: Given a sequence of `ooda_decisions` rows for one run where the trailing run of consecutive rows sharing the same `target_ref` with `incorporated_retrieval_id IS NULL` on each reaches `profile.max_repeated_identical_retrievals`, the next such row shall be recorded with `classification="repeated_unproductive"` instead of `verification_failed_within_compiled_context`/`target_criterion_unresolved`.
- [ ] **CTRL-DECIDE-018** [C]: A row with `incorporated_retrieval_id` set (genuinely new evidence was incorporated since the previous attempt against the same target) shall reset the trailing-run count to zero for the purposes of `CTRL-DECIDE-017` — new evidence, even against the same target, is never counted as unproductive repetition.
- [ ] **CTRL-DECIDE-019** [U]: Recording `classification="repeated_unproductive"` shall not itself call `block_run`, raise, or otherwise change the run's state — enforcement remains exclusively `check_retrieval_limits`'/`check_preflight_limits`' existing job, confirmed by a test asserting the run's `state` column is unchanged immediately after a `repeated_unproductive` row is written.

## Demonstrable incorporation (investigation item, operator instruction)

- [ ] **CTRL-DECIDE-020** [C]: After a `CTRL-DECIDE-010`-style retrieval, the *next* `EXECUTING` attempt's `packing_context.references` (as passed into `_build_packet`) shall include a reference whose `path` equals the retrieved candidate's path.
- [ ] **CTRL-DECIDE-021** [Live]: Against a real fixture (file A initially compiled, file B withheld, B's content required to understand the real defect), after re-orientation retrieves B, the *rendered* worker prompt for the resumed attempt (`worker_adapter.build_worker_messages(packet)`'s actual output) shall contain B's excerpt text — verified at the prompt-construction level, not only via `context_retrievals`/`ooda_decisions` row presence.

## Crash/restart (CTRL-PROP-030)

- [ ] **CTRL-DECIDE-022** [C]: A simulated crash immediately after an `ooda_decisions` row is committed, followed by a fresh `_advance_run` cycle reading only persisted state, shall neither re-create a duplicate row for the same decision nor lose the recorded classification.
- [ ] **CTRL-DECIDE-023** [C]: A simulated crash *before* an `ooda_decisions` write (during `find_deepest_failure_location`'s parse, before any write attempted), followed by a fresh `_advance_run` cycle, shall re-derive the identical classification from the same persisted `run`/`context_retrievals` state — no divergent or duplicate decision for the same verification failure.

## No model-confidence input (CTRL-PROP-031)

- [ ] **CTRL-DECIDE-024** [U]: A worker response (`PatchProposal`) carrying an additional, unexpected field shaped like a confidence/certainty score shall have no effect on any classification in this module — structural review (grep/AST) confirming `failure_analysis.py` and `_handle_verification_failure_reorientation` never read any field from `PatchProposal` beyond `completion_status`/`diff`/`requested_path`/`explanation`, mirroring `CTRL-PROP-016`'s existing method.
