# Controller: OODA Decision/Outcome Ledger and Contradiction-Triggered Re-orientation (M4F.1/M4F.2)

## Context and Design Philosophy

`docs/adr/0017-evidence-driven-ooda-execution.md` establishes that OODA is a lens over the existing controller lifecycle, not a new loop, and that the one new selection mechanism is narrow: on a `VERIFYING` failure, deterministically recognize when the failure's evidence lies outside the currently compiled work packet, and retrieve it through the existing M4C ladder before blindly redispatching. This LLD specifies that mechanism and the decision/outcome ledger it is recorded in. Revised twice against independent review, each round investigating a specific claim rather than accepting the prior round's design at face value — both rounds' findings are folded into one coherent design below, not left as two separate patch layers.

**Investigated, not assumed:**

- **Real pytest traceback format.** Contrary to this milestone's own original architectural proposal (which assumed Python's raw `File "<path>", line N, in <func>` format), a real pytest run with no `--tb` override — this project's actual configuration, confirmed by grepping both `pyproject.toml`s for `tb=`/`addopts` and finding neither set — produces a *different* format: each frame is `<path>:<line>: in <funcname>` except the deepest (actual failure) frame, which is `<path>:<line>: <ExceptionType>` with no `in <funcname>` suffix. Confirmed empirically against a throwaway 3-level call-chain fixture: the deepest frame's line is reliably the *last* `<path>:<line>: ` match in the target test's FAILURES block.
- **Path relativity.** Confirmed empirically: pytest reports paths relative to its invocation CWD. `run_approved_command`'s sandbox already invokes `pytest` with CWD set to the run's worktree root (unchanged) — the parser therefore receives worktree-root-relative paths, matching `resolve_retrieval_request`/`allowed_paths`'s existing expectation.
- **Allowed-paths/readable-evidence separation, re-verified fresh against current code.** `execution.py:257`: `allowed_paths = _allowed_paths_from(compiled)` — computed once, before `_load_accumulated_references`/`_with_extra_references` (`execution.py:264-274`) ever run. `allowed_paths` flows unchanged into `apply_patch_fn(handle.path, proposal.diff, packet.allowed_paths)` (`execution.py:337`) — the write-authorization boundary this milestone never touches.
- **Pytest does not positively confirm a specific node ID passed from stdout alone — verified, per independent review.** Default-verbosity pytest output gives only aggregate counts ("2 failed, 1 passed") and the FAILING tests' own identities; it never states *which* tests passed by name. Absence from the failure list is not proof of a pass — it is equally consistent with the target test never having been collected at all (a `ModuleNotFoundError`/syntax error anywhere in a collected file can abort the *entire* collection phase: a real probe reproduced `!!!! Interrupted: 1 error during collection !!!!`, after which *no* test in that invocation — including ones in unrelated, otherwise-healthy files — ran at all). The smallest reliable, already-built-into-pytest mechanism that positively identifies every *collected* test's outcome without narrowing or weakening the existing suite is `--junitxml=<path>` (purely additive to the existing `pytest` invocation — same tests, same scope, one more reporting flag). Verified empirically against three real cases: (1) a passing test appears as a bare `<testcase .../>` with no child element; (2) a failing test's `<testcase>` has a `<failure>` child; (3) a `skip`/`xfail`-marked test's `<testcase>` has a `<skipped>` child (distinct from a bare pass, closing the exact loophole CTRL-PROP-032 already required); (4) a test whose *containing file* fails to collect produces a synthetic `<testcase>` named after the *module*, with an `<error>` child, and can suppress every other file's testcases entirely from that run's report. **Positive-pass confirmation therefore requires a bare, childless `<testcase>` element for the target's own node ID to be present in the junitxml report — absence of the node ID from the report at all (collection aborted, wrong node ID, truncated report) is never treated as a pass.**
- **Whether a verification-basis modification from an earlier attempt can persist into the winning attempt — investigated directly against the worktree/context-compilation code, not assumed from the diff-only design alone.** `worktree.py:122-127`'s `reset_worktree` performs `git reset --hard <base_sha>` + `git clean -fd`, called unconditionally at the start of *every* `EXECUTING` attempt once the worktree already exists (`execution.py`'s `if worktree_exists_fn(run_id): ... reset_worktree_fn(handle)` branch) — every attempt's diff is applied fresh against the pinned base commit, never against a prior attempt's resulting state. Separately, context compilation/retrieval reads from `repo_path`, the *separate, stable, shared checkout* (established terminology since M4C's own LLD correction, "`repo_path` (shared checkout), not worktree") — never the per-run worktree any attempt's patch touches. **Conclusion: a prior attempt's test/config modification cannot mechanically persist into a later attempt's worktree or into retrieved context; checking only the *winning* attempt's own diff (as originally designed) is therefore sufficient, not merely convenient** — confirmed by how the architecture actually isolates attempts from each other, not assumed from "the last patch is probably what matters."

## Data Model

### New table: `ooda_decisions`

Added to the existing run-ledger SQLite database (`run_ledger.py`), under the same idempotent `PRAGMA table_info`-guarded migration plus one-time file-copy backup that `context_retrievals`/`usage_events` already use.

```sql
CREATE TABLE IF NOT EXISTS ooda_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    run_retry_count INTEGER NOT NULL,             -- run.retry_count, READ at decision time, before any increment this cycle
    run_context_retrieval_count INTEGER NOT NULL, -- run.context_retrieval_count, read the same way
    target_kind TEXT NOT NULL,       -- "acceptance_criterion" | "file" | "evidence_reference"
    target_ref TEXT NOT NULL,        -- the specific criterion text / file path this decision addresses
    classification TEXT NOT NULL,    -- see enum below
    basis TEXT NOT NULL,             -- short deterministic justification
    incorporated_retrieval_id INTEGER, -- nullable FK to context_retrievals.id
    verification_basis_modified INTEGER NOT NULL DEFAULT 0, -- CTRL-PROP-032 extension
    verification_fingerprint TEXT NOT NULL, -- deterministic hash of (failing node-ID set, deepest-frame path:line) for this attempt -- see repeated_unproductive
    recorded_at TEXT NOT NULL,
    UNIQUE (run_id, run_retry_count, run_context_retrieval_count)
)
```

**Replay safety (CTRL-PROP-030), revised after independent review: atomic row insertion is necessary but not sufficient — idempotent *execution* additionally requires a stable identity tying one decision to one originating verification attempt, reused transactionally with the writes it accompanies.**

- **Identity:** `(run_id, run_retry_count, run_context_retrieval_count)` — the run's own two existing counters, read once at the start of `_handle_verification_failure_reorientation`, *before* either is incremented this cycle. This pair is stable for the lifetime of one verification attempt and advances monotonically (one or the other always increments before the next decision is recorded — an ordinary repair retry increments `run_retry_count`; a re-orientation-driven retry increments `run_context_retrieval_count` via the existing M4C counter), so it is a natural, already-existing identity — no new counter is introduced.
- **Idempotent insertion:** the `UNIQUE` constraint above, paired with `INSERT OR IGNORE`, mirrors `usage_events.bifrost_log_id UNIQUE`'s exact, already-proven mechanism. A crash-replay that re-derives the identical decision for the identical (unchanged, because the crash occurred before either counter's increment committed) counter pair is mechanically deduplicated at the database level — not merely "expected to be identical so it doesn't matter."
- **Transactional scope, reusing existing connection discipline:** when a retrieval is warranted (`evidence_beyond_compiled_context`), the `context_retrievals` insert, the `increment_context_retrieval_count` update, and the `ooda_decisions` insert are wrapped in **one** SQLite transaction (a single connection, explicit `BEGIN`/`COMMIT`) — not three independent auto-committing statements. Either all three land or none do; there is no window where the counter advanced without a corresponding ledger row, or a retrieval was recorded without the counter reflecting it. This is an ordinary use of SQLite's existing transaction support (already available via the same connection object every other `run_ledger.py` write already uses), not new infrastructure.
- **Crash-window analysis, walked explicitly per the independent review's request:**
  - *Before the transaction begins* (crash during `find_deepest_failure_location`'s parse, or during `resolve_retrieval_request_fn`'s resolution): nothing is written; the next `_advance_run` cycle finds the run still in `VERIFYING` (the state transition following this decision never committed either), re-runs `run_verifying_step` from scratch — a fresh, idempotent pytest invocation against the worktree (itself reset fresh at `EXECUTING` entry, unaffected by this crash) — and re-derives the identical decision with the identical counter pair, which the `UNIQUE` constraint then accepts as the one true row.
  - *During the transaction* (crash mid-`COMMIT`): SQLite's own atomicity guarantees either the full transaction lands or none of it does — no partial state.
  - *After the transaction commits, before the resulting `RETRY_WAIT`/`FAILED`/`BLOCKED` transition commits*: the decision row, any new `context_retrievals` row, and the counter increment are already durable and correct; the next `_advance_run` cycle finds the run still in `VERIFYING`, re-runs verification (idempotent), and this time `_load_accumulated_references` already picks up the just-retrieved reference (it is in `context_retrievals` with `outcome="resolved"`) — so if the worker's traceback again implicates the *same* path, `resolve_retrieval_request_fn` now returns `duplicate`, not `resolved`, and the re-derived decision correctly classifies `verification_failed_within_compiled_context` rather than re-counting the same evidence as new. The counter pair for *this* re-derived decision differs from the already-committed one (the committed row's `run_context_retrieval_count` already reflects the increment), so it inserts as a **new**, correctly-distinct row — this is not a duplicate of the prior decision, it is the (correct) decision for the *next* attempt, which happens to have converged on "nothing further to add."
- **Duplicate accounting (M4G):** the retrieval itself is a deterministic capability call, consuming no token/cloud budget. Only the worker redispatch does, and that is governed entirely by M4G's own, already-crash-safe mechanism (`reserve_pending_usage`/`usage_events.bifrost_log_id UNIQUE`) — unmodified, untouched, and already proven against exactly this class of crash-replay scenario.

**Classification enum** (revised: six values, `evidence_outside_authorized_scope` added per independent review — see Authorization section):

| Value | Meaning |
|---|---|
| `evidence_beyond_compiled_context` | The target's deepest traceback frame names a path absent from the current packet, and `resolve_retrieval_request_fn` returned `resolved` (genuinely new, non-duplicate, authorized). States only that the reference was absent from this attempt's packet — never a root-cause claim. |
| `evidence_outside_authorized_scope` | The target's deepest traceback frame names a path that resolved `rejected` — outside the run's authorized worktree boundary (a path-escape attempt, or — empirically the common, non-adversarial case — a frame in third-party/stdlib code the traceback legitimately passed through). Distinct from "nothing new to say": something *was* found, but cannot be retrieved. See Authorization section for why this is its own value, not folded into the next one. |
| `verification_failed_within_compiled_context` | The failure traces to evidence already present in the packet (`duplicate`), the candidate doesn't exist (`unresolved`), or no confident candidate could be identified at all (truncated/ambiguous output). Genuinely "nothing further to say." |
| `target_criterion_verified` | The target's node ID is confirmed **positively** passing (a bare, childless `<testcase>` in this attempt's `--junitxml` report — never inferred from absence-from-failures), **and** `verification_basis_modified` is `0`. |
| `target_criterion_unresolved` | The target's node ID is confirmed failing, confirmed present-but-skipped/xfailed, absent from the report entirely (collection aborted or otherwise not executed), or passing with `verification_basis_modified=1`. |
| `repeated_unproductive` | A same-target, no-new-evidence, **no-changed-verification-fingerprint** repetition pattern — precisely defined below. Observability only. |

### `verification_basis_modified` — CTRL-PROP-032 extension (independent-review finding 2, round 1)

Unchanged from the prior round: before classifying `target_criterion_verified`, the winning patch's already-validated diff (`proposal.diff`) is checked against (a) the targeted test's own file and (b) a fixed list of recognized pytest-configuration paths (`conftest.py` anywhere in the worktree, `pytest.ini`, `setup.cfg`, `pyproject.toml`). Touching either sets `verification_basis_modified=1` and withholds `target_criterion_verified` regardless of the test's own pass/fail outcome. **Confirmed this round (see Context section) that only the *current* attempt's diff need be checked** — the hard worktree reset per attempt and the shared-checkout-only context path make a prior attempt's modification mechanically unable to reach the winning attempt.

### `verification_fingerprint` — deterministic progress signal (independent-review finding, round 2)

**Investigated:** the round-1 `repeated_unproductive` definition keyed stagnation *only* on "no new file retrieved between attempts at the same target," which would misclassify real, retrieval-free progress as stagnation — e.g. attempt N fails with `ZeroDivisionError` at `helper.py:2`; attempt N+1 (same target, no retrieval) fails with a *different* error, or the same error at a *different* line, or the previously-failing test's sibling tests in the same file now additionally pass — all genuine, deterministic evidence of movement that the round-1 definition would have lumped in with true repetition.

**Fix:** every `ooda_decisions` row records `verification_fingerprint` — a canonical string (e.g. a stable hash) over `(sorted(failing_node_ids_from_junitxml), deepest_frame_path, deepest_frame_line)` for *this* attempt's verification result. `repeated_unproductive`'s trailing-run condition (below) requires the fingerprint to be *identical* to the immediately preceding attempt's, in addition to the existing same-target/no-new-evidence conditions — a changed fingerprint, even with zero retrieval activity, always resets the run-length to zero, correctly recognizing deterministic movement (an eliminated failure, a shifted failure line, a different exception) as real progress rather than unproductive repetition.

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
    """Locate the target test's own FAILURES block and return the *last*
    `<path>:<line>: ` match in it. Returns None if the block cannot be
    confidently located -- never guesses."""

def parse_junit_outcome(junit_xml: str, target_node_id: str) -> JunitOutcome:
    """Positive pass/fail/error/skip/absent classification for one node
    ID from a real --junitxml report. "absent" (no matching <testcase>
    element at all) is its own outcome, distinct from "passed" -- covers
    both a genuinely-not-run test and an aborted collection phase."""

def verification_fingerprint(junit_xml: str, deepest: FailureLocation | None) -> str:
    """Deterministic fingerprint over the sorted set of failing node IDs
    (from the same junit report) and the deepest failure frame, if any."""


# execution.py -- new, beside _handle_needs_more_context

def _handle_verification_failure_reorientation(
    run: dict,
    repo_path: Path,
    verify_result: CapabilityResult,  # now includes the --junitxml report path/content
    target_node_id: str,
    packing_context: CompiledContext,
    *,
    resolve_retrieval_request_fn,
    record_context_retrieval_fn,
    increment_context_retrieval_count_fn,
    record_ooda_decision_fn,  # wraps the single transaction described above
    check_retrieval_limits_fn: Callable[..., GuardOutcome] = check_retrieval_limits,
    db_path: Path | None = None,
    profile: ResourceProfile = DEFAULT_PROFILE,
) -> None:
    """Called from run_verifying_step's failure branch. Records exactly
    one ooda_decisions row per distinct (run_retry_count,
    run_context_retrieval_count) pair; never itself changes the run's
    state -- that remains orchestrator.py's job."""
```

No new capability type is registered. Retrieval reuses `resolve_retrieval_request_fn`/`record_context_retrieval_fn`/`increment_context_retrieval_count_fn` exactly as `_handle_needs_more_context` already does — same function, same capability (`read_file`), same path-containment gate, same `context_retrievals` table and outcome enum.

**Verification command change, additive only:** `run_verifying_step`'s existing `pytest` invocation gains `--junitxml=<run-scoped temp path>` — the *same* command, same scope, same tests; one additional, standard, built-into-pytest reporting flag. Nothing about which tests run, or how many, changes.

## Authorization and Context Boundaries (CTRL-PROP-029, operator refinement 2; revised per independent review)

**Round-1 design said a `rejected` retrieval outcome degrades silently to "nothing new to say" (`verification_failed_within_compiled_context`), identical to an `unresolved`/`duplicate` outcome. Independent review correctly identified this as inconsistent with ADR-0017 Decision 4's "the run blocks or requests clarification rather than silently expanding scope" — a rejection is not the same kind of "nothing to add" as a reference that's simply missing or already known, and folding it into the same bucket hides exactly the signal that language was asking to surface.**

**Resolved by giving `rejected` its own classification, `evidence_outside_authorized_scope`, rather than by making the run hard-block on every occurrence:**

1. A candidate path is **never** used directly — always passed through the existing `resolve_retrieval_request_fn`/path-containment check (`CTRL-PROP-012`), with the same fail-closed behavior on an escape attempt, regardless of what the parser extracted.
2. `allowed_paths` is never written to by this mechanism (Context section, re-verified). A resolved reference is added only to `packing_context.references`, never to `allowed_paths`.
3. **`resolved`, non-duplicate** → `evidence_beyond_compiled_context` (new evidence added, retrieval recorded).
4. **`duplicate` or `unresolved`** → `verification_failed_within_compiled_context` (genuinely nothing further to say — the candidate is already known, or doesn't exist).
5. **`rejected`** → `evidence_outside_authorized_scope` — recorded as its *own*, visible classification, never collapsed into "nothing to say." This *is* the "request clarification" ADR-0017 Decision 4 calls for: the classification itself is the durable, queryable surface a human reviewing the run's decision history (or the GitHub Reporter's progress comments, which can now cite it) sees — "MODOK noticed a candidate location it could not retrieve" — rather than a signal that silently vanishes into an undifferentiated bucket. **It does not itself transition the run to `BLOCKED`** — a hard block on every occurrence was considered and rejected as disproportionate: a real, non-adversarial defect trace frequently passes through third-party/stdlib code (confirmed empirically — `--tb=native` probing showed `pluggy`/`site-packages` frames for an ordinary exception propagating through a dependency), which is legitimately outside any worktree's authorization and is not evidence of anything wrong. The run instead proceeds with its ordinary, unchanged-context retry (no new authority granted, no retrieval performed) — identical mechanics to `verification_failed_within_compiled_context`'s retry path, differing only in which classification is recorded. If this pattern *itself* recurs without resolution, the existing `repeated_unproductive`/circuit-breaker machinery (unchanged) already provides the backstop — no second escalation mechanism is introduced to handle a repeat of this specific classification.

This resolves the discrepancy explicitly: `rejected` (authorization exceeded) is now always distinguishable, in the ledger, from `unresolved`/`duplicate` (missing or already-known evidence) — the three are never conflated, per the independent review's instruction.

## Multiple, irrelevant, truncated, and adversarial tracebacks

- **Multiple failing tests:** `find_deepest_failure_location` only inspects the *target's own* FAILURES block — unrelated failing tests never consulted.
- **Irrelevant (already in context):** resolves `duplicate` → `verification_failed_within_compiled_context`.
- **Outside authorized scope:** resolves `rejected` → `evidence_outside_authorized_scope` (see above — no longer folded into "nothing new").
- **Truncated output:** no confident match, or the junit report's target node ID is entirely absent (including a suppressed-by-collection-error report) → treated as "not confirmed," never a guess, never an inferred pass.
- **Adversarial traceback content:** defeated at the existing containment check regardless of what the parser extracted; the parser performs no I/O, no `eval`, constructs no shell command.

## `repeated_unproductive` — operational semantics (revised per independent review)

A decision is classified `repeated_unproductive` instead of `verification_failed_within_compiled_context`/`target_criterion_unresolved`/`evidence_outside_authorized_scope` when **all three** hold against the immediately preceding `ooda_decisions` row for this `run_id`:

1. `target_ref` is identical.
2. `incorporated_retrieval_id` is `NULL` on both rows — no new evidence incorporated.
3. **`verification_fingerprint` is identical** — the failing node-ID set and deepest-frame location are *exactly* unchanged, not merely "no file was fetched." A changed fingerprint (an eliminated failure, a different exception, a shifted line) always resets the trailing-run count to zero, **even with zero retrieval activity** — deterministic verification movement is recognized as progress independent of whether anything was retrieved, per the independent review's explicit instruction.

The trailing run-length is compared against the *existing* `profile.max_repeated_identical_retrievals` threshold (M4G) — no new configuration field, no new breaker. **Still purely observational**: recording `repeated_unproductive` never itself calls `block_run`, raises, or mutates `state` — enforcement remains exclusively the pre-existing `check_retrieval_limits`/`check_preflight_limits` bounds. This satisfies the instruction to keep it "observational and bounded in scope" and to avoid a second resource-governance mechanism, while now correctly distinguishing stagnation from silent, retrieval-free engineering movement.

## Demonstrable incorporation of newly acquired evidence

Unchanged from round 1: `_load_accumulated_references`/`_with_extra_references`/`build_worker_messages` (all M4C, reused unchanged) carry a retrieved reference into the next attempt's rendered prompt. Verification requirement: assert the retrieved content's excerpt appears in the *rendered* prompt text for the resumed attempt, not merely that a ledger row exists (CTRL-PROP-035).

## Comparative effectiveness — cross-reference

M4F.0/M4F.3's benchmark design is specified separately in `docs/llds/ctrl-ooda-benchmark.md`.

## Decisions & Alternatives

1. **One append-only row per decision, identity-keyed by `(run_id, run_retry_count, run_context_retrieval_count)`, inserted `INSERT OR IGNORE` under a `UNIQUE` constraint — not merely "complete at write time."** Round 1's "complete at write time, so crash-safe by construction" claim was correct about *content* but not about *duplicate insertion*; round 2 added the explicit identity key and the transactional scope spanning the accompanying `context_retrievals`/counter writes, reusing `usage_events.bifrost_log_id UNIQUE`'s exact, already-proven pattern rather than inventing a new one.
2. **`evidence_outside_authorized_scope` is a new, sixth classification value, not a hard `BLOCKED` transition.** Alternative (block the run on any `rejected` outcome) rejected as disproportionate given how often a real traceback legitimately passes through third-party/stdlib code — confirmed empirically, not assumed.
3. **`verification_basis_modified` checks only the winning attempt's own diff.** Confirmed sufficient (not merely convenient) by verifying the per-attempt hard worktree reset and the shared-checkout-only context path mechanically prevent any earlier attempt's modification from reaching the winning one.
4. **`repeated_unproductive` adds a fingerprint-equality condition, reusing the existing threshold unchanged.** Rejected alternative: a separate "stagnation" counter distinct from the existing repeated-retrieval breaker — rejected as an unnecessary second mechanism; the fingerprint condition refines what counts toward the *existing* counter rather than adding a new one.
5. **`--junitxml` added to the existing `pytest` invocation, purely additively.** Alternative (`-v`/verbose text parsing) rejected as less reliable — structured XML gives an unambiguous per-test outcome without relying on text-column parsing of human-readable output not designed for machine consumption.

## Open Questions & Future Decisions

### Resolved (this and the prior LLD round)

- Real pytest traceback format; path relativity; allowed-paths/readable-evidence separation (round 1).
- Positive pass confirmation requires `--junitxml`, not absence-from-failures (round 2, empirically confirmed, including the collection-abort case).
- Cross-attempt worktree/context isolation confirmed structurally sufficient for `verification_basis_modified`'s single-diff check (round 2).
- Replay-safety identity key and transactional scope (round 2).
- Authorization-rejection vs. missing/duplicate/irrelevant evidence, now distinguishable in the ledger (round 2).
- Stagnation vs. silent deterministic progress, via `verification_fingerprint` (round 2).

### Deferred

- Whether `verification_basis_modified`'s fixed pytest-config path list needs to be configurable per project — revisit only if a real project's layout needs a different set.
- The exact `classname` construction rule `parse_junit_outcome` uses to map a node ID to junitxml's `classname`/`name` attributes for a class-based (`Class::method`) test — confirmed for a bare function; a nested-class case should be spot-checked empirically during implementation, not assumed from the function case alone.
- Generalizing `find_deepest_failure_location`/`parse_junit_outcome` beyond plain pytest — explicitly out of scope.

## References

- `docs/adr/0017-evidence-driven-ooda-execution.md` (including both addenda)
- `docs/specs/ctrl-ooda-decision.md` (EARS specs for this LLD)
- `docs/controller-property-register.md` — CTRL-PROP-027 through CTRL-PROP-036
- `docs/llds/ctrl-context-retrieval.md` (M4C mechanism reused unchanged throughout)
- `docs/llds/ctrl-resource-guard.md` (M4G circuit breakers/accounting reused unchanged throughout)
