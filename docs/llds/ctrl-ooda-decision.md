# Controller: OODA Decision/Outcome Ledger and Contradiction-Triggered Re-orientation (M4F.1/M4F.2)

## Context and Design Philosophy

`docs/adr/0017-evidence-driven-ooda-execution.md` establishes that OODA is a lens over the existing controller lifecycle, not a new loop, and that the one new selection mechanism is narrow: on a `VERIFYING` failure, deterministically recognize when the failure's evidence lies outside the currently compiled work packet, and retrieve it through the existing M4C ladder before blindly redispatching. This LLD specifies that mechanism and the decision/outcome ledger it is recorded in.

**Investigated, not assumed, before finalizing this design:**

- **Real pytest traceback format.** Contrary to this milestone's own original architectural proposal (which assumed Python's raw `File "<path>", line N, in <func>` format), a real pytest run with no `--tb` override — this project's actual configuration, confirmed by grepping both `pyproject.toml`s for `tb=`/`addopts` and finding neither set — produces a *different* format: each frame is `<path>:<line>: in <funcname>` except the deepest (actual failure) frame, which is `<path>:<line>: <ExceptionType>` with no `in <funcname>` suffix. Confirmed empirically against a throwaway 3-level call-chain fixture (`helper.py` ← `pkg/deep.py:level_two` ← `pkg/deep.py:level_one` ← `test_deep.py`): the deepest frame's line (`helper.py:2: ZeroDivisionError`) is reliably the *last* `<path>:<line>: ` match before the next failure's header or the `short test summary info` divider, and the test file's own call-site line (`test_deep.py:4: `) appears earlier in the block, never last. Node IDs in `short test summary info` (`FAILED <path>::<Class>::<method> - ...` / `FAILED <path>::<function> - ...`) match the project's established `path::Class::method`/`path::function` convention exactly.
- **Path relativity.** Confirmed empirically: pytest reports paths relative to its invocation CWD, not absolute, and not necessarily repo-root-relative if invoked from elsewhere. `run_approved_command`'s sandbox already invokes `pytest` with CWD set to the run's worktree root (unchanged by this milestone) — the LLD's parser therefore receives worktree-root-relative paths, matching what `resolve_retrieval_request`/`allowed_paths` already expect. This is a reused invariant, not a new one; it is called out here because it was verified against the real sandbox invocation, not assumed from the probe alone.
- **Allowed-paths/readable-evidence separation in current code, re-verified fresh for this LLD (not from memory of an earlier audit).** `execution.py:257`: `allowed_paths = _allowed_paths_from(compiled)` — computed once, from the *originally compiled* context only, **before** `_load_accumulated_references`/`_with_extra_references` (`execution.py:264-274`) ever run. `allowed_paths` flows unchanged into `_build_packet` and into `apply_patch_fn(handle.path, proposal.diff, packet.allowed_paths)` (`execution.py:337`) — the write-authorization boundary. M4F.2 adds references to `packing_context.references` through exactly this existing M4C mechanism and touches `allowed_paths` nowhere — the separation this milestone's authorization properties (CTRL-PROP-029) require already exists structurally in the code this LLD extends, and needs zero new code to preserve.

## Data Model

### New table: `ooda_decisions`

Added to the existing run-ledger SQLite database (`run_ledger.py`), under the same idempotent `PRAGMA table_info`-guarded migration plus one-time file-copy backup that `context_retrievals`/`usage_events` already use.

```sql
CREATE TABLE IF NOT EXISTS ooda_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,       -- "acceptance_criterion" | "file" | "evidence_reference"
    target_ref TEXT NOT NULL,        -- the specific criterion text / file path this decision addresses
    classification TEXT NOT NULL,    -- see enum below
    basis TEXT NOT NULL,             -- short deterministic justification, e.g. "traceback deepest frame: helper.py:2" or "node-id <x> passed in full suite run"
    incorporated_retrieval_id INTEGER, -- nullable FK to context_retrievals.id; set when this decision's classification is backed by a specific new retrieval
    verification_basis_modified INTEGER NOT NULL DEFAULT 0, -- CTRL-PROP-032 extension; see below
    recorded_at TEXT NOT NULL
)
```

**Deliberately append-only, one row per decision, complete at write time — no two-phase "decision written, outcome pending" window.** This is a design correction from the Phase 2 architectural sketch, made while investigating crash-safety (per the operator's explicit instruction to investigate rather than assume): the original sketch implied a decision row created at dispatch time and mutated later with an outcome. Investigating how that interacts with a crash found no clean way to define "resuming a half-recorded decision" that wouldn't need a second, bespoke recovery mechanism. The actual mechanism below never needs one: classification is always computed **synchronously**, in the same function call that handles the `VERIFYING` failure or the next attempt's result — by the time a row is written, its `classification` is already known. A crash before the write: the write never happened, SQLite's own atomicity guarantees no partial row, and the next `_advance_run` cycle re-derives the same classification from the same persisted `run`/`context_retrievals` state (idempotent by construction, the same property `context_retrievals`/`run_transitions` already rely on). No new recovery logic is required. This directly answers CTRL-PROP-030's replay-safety requirement.

**Classification enum** (`docs/adr/0017`'s Decision 5, as refined by this LLD):

| Value | Meaning |
|---|---|
| `evidence_beyond_compiled_context` | The targeted failure's deepest traceback frame names a path absent from the current work packet, and it resolved successfully (and non-duplicate) through the existing `resolve_retrieval_request` mechanism. States only that the reference was absent from this attempt's compiled packet — never a claim about authorization (separate; see Authorization section) or root cause. |
| `verification_failed_within_compiled_context` | The failure traces to evidence already present in the compiled packet, or no confident out-of-context reference could be identified (truncated output, ambiguous traceback, or the candidate resolved as `duplicate`/`unresolved`/`rejected`). |
| `target_criterion_verified` | The specific targeted test, identified by node ID from the existing full, unnarrowed verification run, is confirmed to have flipped from failing to passing, **and** `verification_basis_modified` is `0` for this attempt (see CTRL-PROP-032 extension below). |
| `target_criterion_unresolved` | The targeted test still fails, or it passes but `verification_basis_modified` is `1` — the pass cannot be trusted as a genuine fix. |
| `repeated_unproductive` | A same-target, no-new-evidence repetition pattern, precisely defined below — an observability refinement of `verification_failed_within_compiled_context`/`target_criterion_unresolved`, never itself an enforcement mechanism. |

### `verification_basis_modified` — CTRL-PROP-032 extension (independent-review finding 2)

**Investigated:** the original CTRL-PROP-032 covered only "the test was skipped/deselected" — a worker could still manufacture a pass by weakening the targeted test's own assertion, or by modifying pytest configuration (`conftest.py`, `pytest.ini`, `setup.cfg`, or `pyproject.toml`'s `[tool.pytest.ini_options]` table) so a genuinely-failing check no longer fails, without ever touching the fix the ticket actually needed. Neither is a skip/deselection, so the original property's evidence design would not have caught it.

**Mechanism, reusing data already in hand — no new capability, no new file read:** the patch that just produced this attempt's verification result is already available as `proposal.diff` (the worker's own structured output, already validated by `apply_patch`). Before classifying `target_criterion_verified`, the diff's touched-paths list (already computed by `apply_patch`'s own path-containment check, `execution.py`'s existing call site) is checked against two sets: (a) the targeted test's own file (from `target_ref` when `target_kind == "acceptance_criterion"` names a test path, or derived from the node ID), and (b) a small, fixed list of recognized pytest-configuration paths (`conftest.py` anywhere in the worktree, `pytest.ini`, `setup.cfg`, `pyproject.toml`). If the diff touches either, `verification_basis_modified = 1` and the classification degrades to `target_criterion_unresolved` — even though the test genuinely executed and passed, the same patch that made it pass could have done so by weakening the check, and this milestone does not attempt to semantically distinguish a legitimate test fix from a weakening; it conservatively withholds `target_criterion_verified` either way, leaving it to human review (the flag is visible on the ledger row). This keeps the check purely mechanical (file-touched, not content-semantic), consistent with "deliberately narrow."

### Module Layout

```python
# failure_analysis.py -- new, small, pure-function module (not a capability)

@dataclass(frozen=True)
class FailureLocation:
    path: str
    line: int

def find_deepest_failure_location(
    pytest_stdout: str, target_node_id: str
) -> FailureLocation | None:
    """Locate the target test's own FAILURES block (bounded by the next
    failure's header or the `short test summary info` divider) and return
    the *last* `<path>:<line>: ` match in it -- the deepest/actual-failure
    frame, never the test's own call-site line, which always appears
    earlier in the block. Returns None if the target node ID's block
    cannot be confidently located (truncated output, no FAILURES section,
    node ID absent from `short test summary info`) -- never guesses."""


# execution.py -- new, beside _handle_needs_more_context

def _handle_verification_failure_reorientation(
    run: dict,
    repo_path: Path,
    verify_result: CapabilityResult,
    target_node_id: str,
    packing_context: CompiledContext,
    *,
    resolve_retrieval_request_fn,
    record_context_retrieval_fn,
    record_ooda_decision_fn,
    load_ooda_decisions_fn,
    check_retrieval_limits_fn: Callable[..., GuardOutcome] = check_retrieval_limits,
    db_path: Path | None = None,
    profile: ResourceProfile = DEFAULT_PROFILE,
) -> None:
    """Called from run_verifying_step's failure branch, before the
    existing RETRY_WAIT/FAILED/BLOCKED decision. Records exactly one
    ooda_decisions row; never itself changes the run's state or counters
    -- those remain orchestrator.py's/resource_guard's existing job.
    If check_retrieval_limits_fn refuses (the EXISTING M4C/M4G bound is
    already exhausted), records verification_failed_within_compiled_context
    without attempting any parse or retrieval -- this mechanism never
    operates outside the budgets M4C/M4G already enforce."""
```

No new capability type is registered; `find_deepest_failure_location` is an internal pure function, called the same way `repeated_identical_retrieval_run_length` already is. Retrieval of an implicated reference reuses `resolve_retrieval_request_fn`/`record_context_retrieval_fn`/`increment_context_retrieval_count_fn` exactly as `_handle_needs_more_context` already does — same function, same capability (`read_file`), same path-containment gate, same `context_retrievals` table and outcome enum (`resolved`/`stale`/`unresolved`/`rejected`/`duplicate`).

## Authorization and Context Boundaries (CTRL-PROP-029, operator refinement 2)

1. A candidate path from `find_deepest_failure_location` is **never** used directly — it is always passed to the existing `resolve_retrieval_request_fn`, the same function and the same path-containment check (`CTRL-PROP-012`) every other retrieval request already goes through. An adversarial or malformed traceback line (a test deliberately printing a fake `"../../outside.py:1: FakeError"`-shaped string to stdout) is mechanically defeated at this existing gate — rejected, never retrieved — regardless of what the parser extracted.
2. `allowed_paths` is never written to by this mechanism (see Context section above, freshly re-verified against current code). A resolved reference is added only to `packing_context.references` via the existing `_with_extra_references`, for the next attempt's readable evidence — never to `allowed_paths`, which remains fixed to the *originally* compiled context for the lifetime of the run.
3. If `resolve_retrieval_request_fn` returns `rejected` (the reference resolves outside the run's authorized worktree) or `unresolved` (it doesn't exist), the decision classifies as `verification_failed_within_compiled_context` and the run proceeds with an ordinary, unchanged-context retry — identical to today's pre-M4F behavior. Re-orientation can only ever *add* authorized evidence; it never substitutes for or expands authority, and degrades gracefully to the pre-existing behavior whenever it cannot safely add anything.

## Multiple, irrelevant, truncated, and adversarial tracebacks (investigated per operator instruction)

- **Multiple failing tests in one verification run:** `find_deepest_failure_location` is always called with a specific `target_node_id` (the decision's own named target, CTRL-PROP-027) and only inspects that test's own FAILURES block — unrelated tests' failures are never consulted. Which test is "the target" for a given attempt is the test tied to the ticket's acceptance criteria (already the only test `_build_packet`'s `acceptance_criteria` references) — not a new concept this LLD introduces.
- **Irrelevant reference (already in context):** resolved via the *existing* `resolve_retrieval_request_fn`, which returns `duplicate` for a reference already present in `packing_context.references` (the same check `_handle_needs_more_context` already performs) — classified `verification_failed_within_compiled_context`, not treated as new evidence.
- **Truncated output:** `CapabilityResult.stdout_excerpt` is already byte-bounded (CTRL-PROP-017). If the target node ID never appears in a `short test summary info` line, or its FAILURES block has no closing `<path>:<line>: ` match before the text ends, `find_deepest_failure_location` returns `None` — classified `verification_failed_within_compiled_context`, never a guessed/partial path.
- **Adversarial traceback content:** covered by the Authorization section above — nothing extracted is trusted until it passes the existing containment check; the parser itself performs no I/O, no `eval`, and constructs no shell command from the parsed text.

## `repeated_unproductive` — operational semantics (operator refinement 4)

**Definition, reusing existing counters, never a new enforcement mechanism:** a decision is classified `repeated_unproductive` instead of `verification_failed_within_compiled_context`/`target_criterion_unresolved` when **both** hold:

1. `target_ref` is identical to the immediately preceding `ooda_decisions` row for this `run_id`.
2. `incorporated_retrieval_id` is `NULL` on both this row and the immediately preceding one against that same target — i.e., no genuinely new evidence (`context_retrievals.outcome = "resolved"`, non-duplicate) was added between the two attempts.

The trailing run-length of consecutive rows satisfying both conditions is compared against `profile.max_repeated_identical_retrievals` — **the exact same existing threshold `check_retrieval_limits` already enforces for repeated identical retrieval requests (M4G)**, applied here to "repeated same-target, no-new-evidence decisions" as a natural generalization, not a new config field or a new breaker. **`repeated_unproductive` is purely an observability label on the decision ledger.** It does not itself block, fail, or retry anything — the run continues to be governed exclusively by the pre-existing `check_retrieval_limits`/`check_preflight_limits` bounds, which independently trip (to `BLOCKED`) once their own thresholds are reached, exactly as they already do today. This satisfies the instruction to reuse existing circuit breakers rather than build a parallel one, while still giving a human reviewer (or M4F.3's benchmark) a precise, queryable distinction between "retrying with new evidence each time" and "retrying against the same unresolved target with nothing new."

## Demonstrable incorporation of newly acquired evidence (investigated per operator instruction)

A decision's `incorporated_retrieval_id` points at the specific `context_retrievals.id` row the classification is based on. The *mechanism* that makes the next attempt actually use it is entirely M4C's existing, unchanged machinery: `_load_accumulated_references` (`execution.py:122-142`) re-reads every `resolved` `context_retrievals` row for the run and re-resolves it fresh; `_with_extra_references` appends it to `compiled.references`; `worker_adapter.build_worker_messages` renders each reference's excerpt into the "Reference material" section of the next attempt's prompt. **Verification requirement for this LLD's fixture test (not a new mechanism, a new assertion):** the test must confirm this chain end-to-end at the *prompt* level — asserting the retrieved file's content excerpt literally appears in `build_worker_messages`'s rendered output for the resumed attempt — not merely that `context_retrievals`/`ooda_decisions` gained a row. Ledger bookkeeping alone does not prove incorporation; the rendered prompt is the only thing that actually reaches the worker.

## Decision/outcome persistence under crash, retry, worktree, authorization, and M4G accounting (investigated per operator instruction)

- **Crash safety:** covered above — every row is complete at write time; no partial-row recovery logic needed.
- **Worktree state:** unaffected. `ooda_decisions` rows are pointers only (a path string, a node ID, a short basis string) — never worktree content, matching ADR-0007.
- **Authorization:** the redispatch this mechanism leads to goes through the *exact same* `RETRY_WAIT -> EXECUTING` edge, and therefore the *exact same* `check_before_execution` re-check at every boundary (ADR-0009), as any other retry. No new authorization path is introduced.
- **M4G accounting:** the traceback parse and the targeted retrieval are a deterministic capability call (`read_file`), not a worker/model call — they consume no assignment token budget. Only the *redispatch* (the next worker call) consumes budget, exactly as any ordinary retry already does, through the existing `reserve_pending_usage`/`check_preflight_limits` mechanics (M4G), unmodified. No new budget path, no new reservation logic.

## Comparative effectiveness — cross-reference

M4F.0/M4F.3's benchmark design (three-arm comparison, reusing existing capabilities and this mechanism's classification data) is specified separately in `docs/llds/ctrl-ooda-benchmark.md`, to keep this LLD's own segment (the execution/resource-guard boundary) from growing a second, unrelated concern.

## Decisions & Alternatives

1. **One append-only row per decision, complete at write time — not a two-phase decision-then-outcome record.** Selected after investigating crash-safety (above); the original Phase 2 sketch's implied two-phase design was rejected once it became clear classification is always knowable synchronously.
2. **`verification_basis_modified` is a boolean flag on the existing row, not a new outcome category or a new table.** A new category (`target_criterion_verified_requires_review`) was considered and rejected — the existing `target_criterion_unresolved` already correctly represents "not yet trustworthy as resolved"; adding a flag instead of a category keeps the taxonomy from growing, while still making the reason visible.
3. **`repeated_unproductive` reuses `profile.max_repeated_identical_retrievals` as its own threshold**, rather than a new configuration field. Rejected alternative: a dedicated new threshold — rejected as unnecessary generality until evidence (M4F.3) shows the existing one is the wrong size for this purpose.
4. **The traceback parser is a new pure function, not a new capability.** It performs no I/O of its own; all I/O (reading the implicated file) flows through the existing `read_file` capability via `resolve_retrieval_request_fn`, reused unchanged.

## Open Questions & Future Decisions

### Resolved (this LLD)

- Pytest's real default traceback format (empirically verified, not the raw-Python format originally assumed) — the parser's regex targets `<path>:<line>: ` lines, not `File "<path>", line N`.
- Crash-safety design simplified to single-write, complete-at-write-time rows (no two-phase recovery mechanism needed).
- `repeated_unproductive`'s precise operational definition, reusing existing thresholds.

### Deferred

- Whether `verification_basis_modified`'s fixed pytest-config path list needs to be configurable per project (today: `conftest.py`/`pytest.ini`/`setup.cfg`/`pyproject.toml`, hardcoded) — revisit only if a real project's layout needs a different set.
- Generalizing `find_deepest_failure_location` beyond plain pytest output (other test runners, linters) — explicitly out of scope per ADR-0017 Decision 3's narrow-first-slice commitment.

## References

- `docs/adr/0017-evidence-driven-ooda-execution.md`
- `docs/specs/ctrl-ooda-decision.md` (EARS specs for this LLD)
- `docs/controller-property-register.md` — CTRL-PROP-027 through CTRL-PROP-032, CTRL-PROP-034, CTRL-PROP-035
- `docs/llds/ctrl-context-retrieval.md` (M4C mechanism reused unchanged throughout)
- `docs/llds/ctrl-resource-guard.md` (M4G circuit breakers/accounting reused unchanged throughout)
