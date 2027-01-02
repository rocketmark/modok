# Controller: Cognitive Resource Governance (M4G)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4G. Consolidates the five scattered resource checks M4/M4C left spread across `execution.py`/`orchestrator.py` into one `resource_guard` module, adds configurable per-profile budgets, assignment-level cumulative usage accounting reconciled against Bifrost, wires the previously-unused lease mechanism, and gives an authorized operator a narrow, guarded way to resume a budget-exhausted run. Architectural choices recorded in `docs/adr/0016-cognitive-resource-governance.md`.*

## Context and Design Philosophy

M4C proved the "independent, bounded counter, fail closed to `BLOCKED`" pattern for one resource (context retrieval). M4G generalizes that pattern rather than inventing a new one: the same shape — a counter or accounting row, a configured ceiling, a boundary check that fails closed — is applied to assignment-level cumulative token/cloud spend, and the checks that already existed are pulled into one place instead of staying scattered.

**Reuse, not a new mechanism, applies here exactly as it did for M4C.** No new executor, no new run-ledger state, no new authorization mechanism, no new reporting channel. What's new: one config table, one new ledger table (`usage_events`) plus a handful of new columns, one new module (`resource_guard.py`), a fix to wire an existing-but-dormant mechanism (leases), and — found necessary only during this LLD's own drafting, reviewed with the operator a second time — one narrowly-gated new transition edge.

**Why a guarded `BLOCKED → EXECUTING` edge, and why it's safe.** `docs/llds/ctrl-run-ledger.md` documents, as a deliberate M1 scope decision, that resuming a `BLOCKED` run is *not* implemented: a fresh authorizing event produces a new run via a new `candidate_events` row, never a mutation of the old one. That pattern relies on the admission key (`repo:ticket_id:content_hash`) changing — which happens for a GitHub-driven re-authorization (the issue was edited, or the label cycle produced a new journal entry) but **cannot happen for an operator's CLI-driven budget extension**, which has no GitHub event, no content-hash change, and no new `candidate_events` row to originate a new run from. Reusing the "spawn a new run" pattern here would mean either inventing a fake admission-key bump (fragile, and inconsistent with what that key actually means) or discarding the exhausted run's preserved worktree/`context_retrievals`/`usage_events` history and starting over (directly contradicting acceptance criterion 5's "budget exhaustion preserves execution state"). `resume_from_budget_extension()` is therefore a new, narrow function — not a general "unblock" capability — that checks two things before calling `transition(run_id, "EXECUTING", ...)`: the run's `blocked_reason` is exactly `"budget_exhausted"`, and a `budget_extensions` row exists for this run authorized by a human operator on the allowlist. Every other `BLOCKED` cause (revocation, staleness) has no path to this function and remains exactly as unresumable as `docs/llds/ctrl-run-ledger.md` already specifies.

**Assignment-level usage is reconciled from Bifrost's own `logs.db`, directly, by SQLite query — not a new HTTP integration.** `ops/modok-platform/verify_no_content_logging.sh` already established the precedent of querying `~/.modok/bifrost/logs.db` directly for verification; M4D-R's own LLD documents the exact columns (`session_id` = `run_id`, `agent_correlation_id` = `project_slug/ticket_id/retryN`, `prompt_tokens`/`completion_tokens`/`total_tokens`, all populated even with `content_hidden=1`). `reconcile_assignment_usage(run_id)` opens that file read-only and sums every `logs` row whose `session_id` matches, keyed by each row's own `id` for de-duplication — no Bifrost governance-API client, no new dependency. The gateway's own in-process budget check (`_check_bifrost_budget_available`, CTRL-PROP-018) and this reconciliation are independent and serve different purposes: the gateway check is a pre-flight "can I make this one call at all" gate against the virtual key's aggregate budget; reconciliation is a post-hoc "how much has this *run* actually consumed so far" accounting step, read back before authorizing the *next* call for that run.

**Missing or unreadable `logs.db` data is budget-exhausted, never unlimited — extending CTRL-PROP-018's discipline, not inventing a new one.** If the file can't be opened, the query errors, or Bifrost simply hasn't been configured for this deployment, `reconcile_assignment_usage` raises rather than returning zero usage — a caller that can't confirm usage must refuse further calls, exactly as `_check_bifrost_budget_available` already refuses on an unreachable/unconfirmable gateway.

**Repeated-identical-retrieval is a distinct, tighter breaker from the total iteration count M4C already bounds.** `MAX_CONTEXT_RETRIEVALS` bounds *how many* retrievals a run gets, regardless of whether each one is new or repeated (M4C already records `outcome="duplicate"` for a repeat, and it still consumes the shared budget). M4G adds a second, independent check: if the *same* `requested_reference` string appears more than `MAX_REPEATED_IDENTICAL_RETRIEVALS` times in a row in a run's own `context_retrievals` history, the run fails closed immediately, without waiting for the slower total-iteration ceiling — a worker stuck re-requesting the one thing it already has should be caught faster than one that's making genuinely varied (if ultimately unsuccessful) requests.

**Cancellation: documented limitation, not a new mechanism.** Investigation (this LLD's own §Cancellation Investigation) found no server-side cancel/abort endpoint in Bifrost's or oMLX's OpenAI-compatible chat-completions path that this deployment can safely call. `resource_guard`'s circuit breakers stop the controller from dispatching a *further* call; they do not and cannot claim to stop a call already in flight. This is stated once here and not re-litigated per call site.

## Config Shape

New table in the controller's own existing config file, `~/.modok/controller/policy.toml` (not a new file — see ADR-0016 Decision 2's correction):

```toml
[resource_profiles.routine]
max_repair_attempts = 2
max_context_retrievals = 3
max_repeated_identical_retrievals = 2
max_execution_wallclock_seconds = 1800
active_context_token_budget = 8000
reserved_output_tokens = 2000
work_packet_max_bytes = 2_000_000
assignment_token_budget = 200_000
assignment_cloud_budget_usd = 0.0

[resource_profiles.engineering]
max_repair_attempts = 2
max_context_retrievals = 3
max_repeated_identical_retrievals = 2
max_execution_wallclock_seconds = 1800
active_context_token_budget = 32000
reserved_output_tokens = 4000
work_packet_max_bytes = 2_000_000
assignment_token_budget = 1_000_000
assignment_cloud_budget_usd = 0.0

[resource_profiles.research]
max_repair_attempts = 4
max_context_retrievals = 8
max_repeated_identical_retrievals = 3
max_execution_wallclock_seconds = 7200
active_context_token_budget = 64000
reserved_output_tokens = 4000
work_packet_max_bytes = 4_000_000
assignment_token_budget = 5_000_000
assignment_cloud_budget_usd = 5.0

[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
resource_profile = "engineering"   # NEW field on [[projects]]; defaults to "engineering" if omitted
# ...existing fields unchanged
```

`active_context_token_budget`/`reserved_output_tokens`/`work_packet_max_bytes` replace `execution.py`'s `TOKEN_BUDGET`/`RESERVED_OUTPUT_TOKENS`/`WORK_PACKET_MAX_BYTES`; `max_repair_attempts`/`max_context_retrievals`/`max_execution_wallclock_seconds` replace the identically-named existing constants. `assignment_token_budget`/`assignment_cloud_budget_usd` are new. `assignment_cloud_budget_usd = 0.0` is the default-safe value — a profile that never expects cloud spend fails closed the first time any cost is attributed to it, rather than silently permitting an unbudgeted cloud call.

A project's `[[projects]]` entry missing `resource_profile` defaults to `"engineering"` (today's existing hardcoded values, unchanged behavior). The three shipped profiles are not exhaustive or hardcoded identifiers — `PolicyConfig.resource_profiles` is a `dict[str, ResourceProfile]` keyed by whatever names appear in the TOML, so an operator may add more; `"routine"`/`"engineering"`/`"research"` are this milestone's own shipped defaults, not a closed enum.

## Data Model

Additive to the existing run-ledger SQLite database (`~/.modok/controller/run_state.db`), migrated idempotently exactly like M4C's own columns (`_migrate_runs_table_for_m4g`, file-copy backup before any `ALTER TABLE` on a pre-existing database, per ADR-0003):

```sql
-- existing `runs` table gains four columns
ALTER TABLE runs ADD COLUMN resource_profile TEXT NOT NULL DEFAULT 'engineering';
ALTER TABLE runs ADD COLUMN assignment_token_budget INTEGER;       -- pinned at AUTHORIZED->EXECUTING
ALTER TABLE runs ADD COLUMN assignment_cloud_budget_usd REAL;      -- pinned at AUTHORIZED->EXECUTING
ALTER TABLE runs ADD COLUMN parent_run_id TEXT;                    -- M5 extensibility stub, unused until M5

-- new table: pointer/aggregate-only usage accounting (CTRL-PROP-017)
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    bifrost_log_id INTEGER NOT NULL UNIQUE,   -- the `logs.id` row this was reconciled from
    tokens_prompt INTEGER NOT NULL DEFAULT 0,
    tokens_completion INTEGER NOT NULL DEFAULT 0,
    tokens_reasoning INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    recorded_at TEXT NOT NULL
);

-- new table: operator-authorized budget extensions (and pause/resume), each its own authorizing event
CREATE TABLE IF NOT EXISTS budget_extensions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    extension_type TEXT NOT NULL,      -- "extend_tokens" | "extend_cloud_usd" | "resume"
    amount REAL,                       -- NULL for "resume" (no budget change, just permission to continue)
    authorized_by TEXT NOT NULL,       -- GitHub login; must be on policy.approved_operators
    justification TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```

`bifrost_log_id UNIQUE` is the mechanism preventing double-counting: reconciling the same run twice, or reconciling after a restart, re-inserts nothing for a `logs.id` already present — `INSERT OR IGNORE` — so repeated reconciliation converges to the real total rather than accumulating it repeatedly (acceptance criterion 9).

`resource_profile`/`assignment_token_budget`/`assignment_cloud_budget_usd` are pinned once, at the same point `execution_started_at` already is (`check_before_execution`'s first `AUTHORIZED → EXECUTING` transition) — never recomputed on a later `RETRY_WAIT → EXECUTING` re-entry, matching M4C's existing rationale for `execution_started_at` exactly (recomputing would let a later policy change silently move the goalposts mid-run).

### One new transition edge

```python
TRANSITIONS["BLOCKED"] = {"EXECUTING"}  # NEW -- guarded, see resume_from_budget_extension below
```

No other edge changes. `ALL_STATES` is unchanged (no new state).

## Module Layout

```
controller/src/modok_controller/
    policy.py            # + ResourceProfile, PolicyConfig.resource_profiles, ProjectPolicy.resource_profile
    run_ledger.py         # + usage_events/budget_extensions tables, 4 new runs columns, new migration,
                           #   record_usage_event, load_usage_totals, record_budget_extension,
                           #   resume_from_budget_extension, TRANSITIONS["BLOCKED"] edge
    resource_guard.py     # NEW -- the consolidated circuit breaker
    orchestrator.py        # + lease acquire/release around EXECUTING dispatch; calls resource_guard
    execution.py           # resource_guard.check_preflight_limits/check_retrieval_limits replace the
                           #  3 scattered M4C-era checks;
                           #  MAX_* module constants become resource_guard's profile-resolved fallbacks
    cli.py                 # + `budget show|extend`, `pause`, `resume` commands
```

### `policy.py`

```python
@dataclass(frozen=True)
class ResourceProfile:
    name: str
    max_repair_attempts: int = 2
    max_context_retrievals: int = 3
    max_repeated_identical_retrievals: int = 2
    max_execution_wallclock_seconds: int = 1800
    active_context_token_budget: int = 32_000
    reserved_output_tokens: int = 4_000
    work_packet_max_bytes: int = 2_000_000
    assignment_token_budget: int = 1_000_000
    assignment_cloud_budget_usd: float = 0.0

DEFAULT_RESOURCE_PROFILES: dict[str, ResourceProfile] = {
    "routine": ResourceProfile(name="routine", active_context_token_budget=8_000, assignment_token_budget=200_000, ...),
    "engineering": ResourceProfile(name="engineering", ...),  # today's existing hardcoded values
    "research": ResourceProfile(name="research", max_repair_attempts=4, active_context_token_budget=64_000, ...),
}

# ProjectPolicy gains:
resource_profile: str = "engineering"

# PolicyConfig gains:
resource_profiles: dict[str, ResourceProfile]  # parsed from [resource_profiles.*], falls back to
                                                # DEFAULT_RESOURCE_PROFILES for any name not overridden

def resolve_profile(self, project_slug: str) -> ResourceProfile:
    """Project not enrolled, or names a profile not defined anywhere -> raises,
    never silently falls back to an arbitrary default (fail-closed on
    misconfiguration, consistent with CTRL-POLICY-002's existing
    "unenrolled project has no policy" discipline)."""
```

### `resource_guard.py` (new)

**Two entry points, not one — found necessary while drafting this section.** An earlier draft of this LLD proposed a single `check_limits` evaluating all five bounds upfront, before any worker call. That can't work for two of them: whether a context-retrieval request will even occur, and which reference it names, is only known *after* the worker responds `needs_more_context` — checking the retrieval-iteration and repeated-identical bounds before that response would either mean checking them meaninglessly early (nothing to compare the "repeated" request against yet) or checking them twice. The three bounds that *are* knowable before any call (repair attempts so far, wall-clock elapsed, assignment usage so far) are genuinely a preflight gate; the two retrieval-specific bounds are genuinely a decision gate for one specific incoming request. Splitting them is not a stylistic choice — it reflects when each check's inputs actually exist.

```python
@dataclass(frozen=True)
class GuardOutcome:
    allowed: bool
    reason: str | None = None   # populated only when allowed=False

def check_preflight_limits(
    run: dict,
    profile: ResourceProfile,
    *,
    reconcile_assignment_usage_fn=reconcile_assignment_usage,
) -> GuardOutcome:
    """Called once by _advance_run, immediately before dispatching a
    worker call for a run at EXECUTING (replacing that call site's
    existing bare `retry_count >= MAX_REPAIR_ATTEMPTS` check) and again
    after a failed VERIFYING step before deciding RETRY_WAIT vs. FAILED
    (replacing that call site's identical existing check). Checks, in
    cheapest-first order:

    1. repair attempts >= profile.max_repair_attempts                  -> existing M4.4 check, relocated
    2. wall-clock elapsed > profile.max_execution_wallclock_seconds     -> existing M4C check, relocated
    3. assignment usage (reconciled) >= assignment_token_budget or
       >= assignment_cloud_budget_usd                                   (NEW, the only check that
       does file I/O -- deliberately last)

    Any failing check returns GuardOutcome(allowed=False, reason=<specific>)
    immediately. reconcile_assignment_usage_fn raising
    (Bifrost unreadable/unconfirmable) is treated identically to "budget
    exhausted", per CTRL-PROP-021 -- never re-raised past this function,
    never treated as "usage unknown, permit the call"."""

def check_retrieval_limits(
    run: dict,
    profile: ResourceProfile,
    *,
    load_context_retrievals_fn=load_context_retrievals,
    db_path: Path | None = None,
) -> GuardOutcome:
    """Called only from _handle_needs_more_context, once a worker has
    actually responded needs_more_context and before deciding whether to
    honor that specific request. Checks, in cheapest-first order:

    1. context retrievals >= profile.max_context_retrievals             -> existing M4C check, relocated
    2. repeated-identical retrieval run-length >
       profile.max_repeated_identical_retrievals                        (NEW)

    check_retrieval_limits does no file I/O and never calls
    reconcile_assignment_usage_fn -- assignment-budget exhaustion is
    check_preflight_limits' concern, already evaluated before this
    attempt's worker call was ever dispatched."""

def repeated_identical_retrieval_run_length(retrievals: list[dict]) -> int:
    """Length of the trailing run of identical requested_reference values
    in a context_retrievals history already in first-requested-first
    order -- e.g. [a, b, b, b] -> 3, [a, b, a] -> 1. Pure function, no I/O,
    exists separately from check_retrieval_limits for direct unit testing."""

def reconcile_assignment_usage(
    run_id: str,
    *,
    logs_db_path: Path = BIFROST_LOGS_DB_PATH,  # ~/.modok/bifrost/logs.db
    record_usage_event_fn=record_usage_event,
    run_ledger_db_path: Path | None = None,
) -> UsageTotals:
    """Opens logs_db_path read-only (sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    -- never writes to Bifrost's own database), selects every `logs` row
    with session_id = run_id not already present in usage_events
    (LEFT JOIN ... WHERE usage_events.id IS NULL, keyed by logs.id =
    usage_events.bifrost_log_id), inserts one usage_events row per new
    logs row (INSERT OR IGNORE, so a race with a concurrent reconciliation
    of the same run converges rather than erroring), and returns the
    run's running totals (sum over every usage_events row for this
    run_id, old and new together). Raises ReconciliationUnavailableError
    -- never returns a zero/empty UsageTotals -- when logs_db_path cannot
    be opened or queried."""
```

### `run_ledger.py` additions

```python
RESUMABLE_BLOCKED_REASON_PREFIXES = frozenset({"budget_exhausted", "paused_by_operator"})

def resume_from_budget_extension(run_id: str, *, path: Path | None = None) -> None:
    """Requires: run.blocked_reason in RESUMABLE_BLOCKED_REASON_PREFIXES, and at
    least one budget_extensions row exists for this run_id with
    extension_type in ("extend_tokens", "extend_cloud_usd", "resume") --
    checked here, not trusted from the caller, so this function alone is
    the enforcement point regardless of what calls it (CLI today,
    conceivably something else later). An operator's plain `pause` sets
    blocked_reason="paused_by_operator" (not "budget_exhausted") so the two
    causes stay distinguishable in run history, but both resume through
    this same guarded edge and both require an authorizing
    budget_extensions record -- a bare "resume" extension_type with
    amount=None is that record for the pause case, no new table needed.
    Revocation and stale-authorization BLOCKED runs are not in
    RESUMABLE_BLOCKED_REASON_PREFIXES and have no path here. Raises
    InvalidTransitionError (reusing the existing exception, not a new
    one) if either precondition fails. On success: transition(run_id,
    "EXECUTING", reason="budget extension authorized", path=path)."""

def record_budget_extension(
    run_id: str, extension_type: str, amount: float | None, authorized_by: str,
    justification: str, *, path: Path | None = None,
) -> None: ...

def record_usage_event(
    run_id: str, bifrost_log_id: int, tokens_prompt: int, tokens_completion: int,
    tokens_reasoning: int, cost_usd: float, *, path: Path | None = None,
) -> None:
    """INSERT OR IGNORE on bifrost_log_id's UNIQUE constraint -- see Data Model."""

def load_usage_totals(run_id: str, *, path: Path | None = None) -> UsageTotals: ...
```

### `execution.py` / `orchestrator.py` wiring

`orchestrator._advance_run` resolves `profile = policy.resolve_profile(run["project_slug"])` once per call and threads it through. At its `EXECUTING`-entry branch (replacing the existing bare `retry_count >= MAX_REPAIR_ATTEMPTS` check) and again after a failed `VERIFYING` step (replacing that branch's identical existing check):

```python
guard_outcome = check_preflight_limits_fn(run, profile)
if not guard_outcome.allowed:
    block_run(run_id, guard_outcome.reason, path=path)   # or fail_run, matching each call site's existing choice
    _cleanup_run_worktree(run, policy, path=path)
    return
```

`execution.py`'s own standalone wall-clock check (`:212-213`) is *removed*, not duplicated — it is now exclusively `check_preflight_limits`' concern, evaluated before `run_executing_step_fn` is even called. `run_executing_step` gains a `profile: ResourceProfile` parameter (defaulting to `ResourceProfile(name="engineering")`, today's exact hardcoded values, so every existing call site that doesn't pass one keeps current behavior unchanged) and a `resource_guard_fn` parameter (defaulting to `check_retrieval_limits`), called from `_handle_needs_more_context` in place of its current bare `context_retrieval_count >= MAX_CONTEXT_RETRIEVALS` comparison:

```python
def _handle_needs_more_context(run, ..., profile, resource_guard_fn=check_retrieval_limits, ...):
    guard_outcome = resource_guard_fn(run, profile)
    if not guard_outcome.allowed:
        return StepResult(outcome="blocked", reason=guard_outcome.reason)
    ...  # unchanged from here: resolve, record, increment, return retry
```

`orchestrator._advance_run`'s `EXECUTING` branch wraps the worker-call dispatch with the existing (previously-unused) lease functions:

```python
if not acquire_lease(run_id, owner=_this_process_identity(), ttl_seconds=LEASE_TTL_SECONDS, path=path):
    return  # another run holds the lease; this cycle leaves this run at EXECUTING, tried again next cycle
try:
    exec_result = run_executing_step_fn(run, policy.local_repo_path, db_path=path)
finally:
    release_lease(run_id, path=path)
```

A lease-acquisition failure is *not* an error or a `BLOCKED` outcome — it means another run is currently using the one-worker-call-at-a-time slot this process enforces; the run simply isn't advanced this cycle and is retried on the next `run_cycle` call, exactly like any other "nothing to do yet" outcome already is.

## Cancellation Investigation

Checked against both paths this deployment actually uses:

- **Bifrost's OpenAI-compatible chat-completions path** (`docs/llds/llm-gateway.md`, `docs.getbifrost.ai`): no per-request cancel/abort endpoint is documented for an in-flight non-streaming completion; Bifrost's own governance API manages keys/budgets/logs, not in-flight request lifecycle.
- **oMLX's native server** (direct-backend mode, no Bifrost): no cancel endpoint either — it is an OpenAI-compatible HTTP server with no out-of-band control channel for a request already being served.

**Finding: no genuine server-side cancel path exists for either backend this deployment is configured to use.** `resource_guard`'s breakers are confirmed, not merely assumed, to be a "stop requesting further calls" mechanism only. This matches `docs/controller-high-level-design.md`'s Worker Adapters note (added alongside ADR-0016) and closes M4G.7 without new code — the milestone's acceptance gate requires documenting this limitation precisely rather than building unverified cancellation, which this LLD now does.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Budget-exhaustion state | Reuse `BLOCKED` + reason, one new guarded `BLOCKED → EXECUTING` edge | New `SUSPENDED` state; spawn a new run on extension | Operator-selected at the HLD review and again on the LLD-phase correction; see ADR-0016 |
| Config file | `~/.modok/controller/policy.toml` (existing controller config) | `~/.modok/config.toml` (diagnostic plane's file, ADR-0016's original wording); a new dedicated file | `policy.toml` already exists for exactly this kind of controller-owned, per-project-scoped config; corrected during LLD drafting once this was noticed — see ADR-0016 Decision 2 |
| Usage reconciliation source | Direct SQLite read of Bifrost's own `logs.db` | A new Bifrost governance-API client; trusting `WorkerCompletionResult.usage` (the backend's self-reported per-call usage, returned synchronously from `complete()`) | Direct-SQLite-read is already this project's established verification pattern (`verify_no_content_logging.sh`); a self-reported per-call number is exactly the kind of "trust the worker's own claim" signal the milestone's own requirements ("distinguish objective progress signals from model-generated claims") ask not to rely on for budget enforcement |
| Repeated-identical-retrieval detection | A separate, tighter, independent breaker (trailing run-length of identical requests) | Fold into the existing `MAX_CONTEXT_RETRIEVALS` ceiling only | A worker stuck on one request should be caught well before a slower-accumulating but genuinely-varied request pattern exhausts the shared iteration budget — conflating the two would make the tighter case indistinguishable from ordinary, if unproductive, variety |
| Lease ownership during EXECUTING | Acquire before `run_executing_step`, release in a `finally`, failure to acquire is a no-op (not `BLOCKED`) | Block the run (`BLOCKED: lease unavailable`) on acquisition failure | Lease contention is expected, transient, single-controller-process behavior (today's ADR-0006 "one worker in flight"), not a terminal condition — `BLOCKED` should mean "this run cannot proceed without a human/operator decision," not "try again next cycle" |
| Cancellation | Document the verified limitation; no new mechanism | Build a best-effort cancel call against an undocumented/unverified endpoint | The milestone's own constraint: "do not claim that cancelling an HTTP request necessarily stops backend computation without verification" — there is nothing verified to wire |

## Open Questions & Future Decisions

### Resolved
1. ✅ Whether `resource_guard.check_preflight_limits` should also subsume the authorization re-check (`check_before_execution`) into one combined function. Kept separate: authorization (ADR-0009, "is this still allowed to run at all") and resource governance (ADR-0016, "has this run's budget run out") are different questions with different authorities and different failure semantics (`REJECTED`/`CANCELLED`/`BLOCKED:stale` vs. `BLOCKED:budget_exhausted`) — merging them would make `check_before_execution`'s already-dense logic harder to reason about for no behavioral gain.
2. ✅ **Whether Bifrost's `logs` table carries a confirmed, stably-named per-request dollar-cost column.** Live-confirmed: yes, a real `cost` column exists (`real` type) on this deployment's actual Bifrost instance. The fallback path (treat as unconfirmed if the column is absent) remains in the code as defensive handling for a different/future Bifrost version, now known not to be needed on this one — not speculative.
3. ✅ **Whether Bifrost's `logs.id` is an integer or a string.** Live-confirmed: a UUID string (`varchar(255)`), not an autoincrement integer. `usage_events.bifrost_log_id` was declared `INTEGER` in the original design; corrected to `TEXT` before any real data existed under the old type.

### Independent review findings (post-PR-#60 review, addressed before declaring M4G complete)

A review of PR #60 raised four findings, all investigated and fixed; see `docs/adr/0016-cognitive-resource-governance.md`'s own addendum for the full narrative. Summary:

1. **The assignment-budget preflight check was a post-consumption breaker, not a pre-consumption ceiling.** Fixed: `check_preflight_limits` now reserves the next call's worst case (`active_context_token_budget + reserved_output_tokens`) before authorizing dispatch, for token budgets. The cloud-budget check remains post-consumption only — no $/token rate exists in this milestone to estimate a dollar worst-case in advance; stated as a real, visible limitation, not hidden. Live-verified with real numbers (`test_m4g_gate_real_omlx.py`).
2. **Unconfirmed Bifrost cost data silently defaulted to `$0.00`, which a cloud-budget check cannot distinguish from confirmed-zero spend.** Fixed: `UsageTotals`/`usage_events` carry a `cost_confirmed` flag; `check_preflight_limits` fails closed on unconfirmed cost whenever a cloud budget is actually configured. (Live verification found the real Bifrost instance's cost data IS confirmable — see Resolved #2 above — so this fix guards a condition that did not actually occur in live testing, but would on a Bifrost version/config lacking the column.)
3. **The CLI's operator-allowlist check is a name check, not authentication — now stated explicitly rather than implied.** The actual security boundary is OS-level access to invoke `modok-controller` at all; this is unchanged from every other command this CLI already had, not a new weaker boundary for budget commands specifically. Verified structurally that no worker-facing module can reach these commands (`execution.py`/`patch_proposal.py`/`worker_adapter.py`/`context_compiler.py` never import `modok_controller.cli`; `cli.py` contains no `eval`/`exec`).
4. **A stale `budget_extensions` row could, in principle, authorize resuming an unrelated, later `BLOCKED` event; the CLI's mutating commands could partially mutate state on a rejected repeat.** Fixed: `resume_from_budget_extension` now requires the authorizing row's `authorizes_block_rowid` to match the run's *current* most-recent `BLOCKED` transition (anchored to `run_transitions.rowid`, not a timestamp — a timestamp-based first draft was found, before shipping, to wrongly validate a same-wall-clock-second stale row, routine under hermetic tests). The CLI's `budget extend`/`pause`/`resume` now check the run's current state before any write, so a rejected repeat mutates nothing.

### Found during live verification itself, not anticipated
- **A real write-visibility lag** (observed up to ~5-6s on this laptop) between a Bifrost call returning and its log row becoming visible to a read-only query. `reconcile_assignment_usage` does not retry (a genuinely-absent row and a momentarily-delayed one read identically from one query); a preflight check running immediately after a call, within that window, could transiently under-count that call's own usage. Not fixed in this pass — recorded as a real, open limitation below.
- **A real `check_preflight_limits` → `reconcile_assignment_usage` path had never actually threaded its own `db_path`** to the run ledger it was supposed to read/write against — every caller silently fell through to the real default `~/.modok/controller/run_state.db` regardless of what path the orchestrator was actually using. Found because hermetic tests using a bare `ResourceProfile()` (non-`None` assignment budgets by its own dataclass defaults) were writing empty schema artifacts to this session's real local `~/.modok/controller/run_state.db` — caught, the stray empty file removed, and `db_path` now threaded end to end (`_advance_run` → `check_preflight_limits` → `reconcile_assignment_usage` → `load_usage_totals`/`record_usage_event`).

### Deferred
000. **GitHub-comment confirmation of a budget extension/pause/resume is not yet wired.** The CLI commands print confirmation to stdout only; `publish_milestone` (reused, no new reporter code) would need a `repo`/`issue_number` the CLI can already read off the run row and a milestone label (e.g. `"budget_extended"`) — small, deferred rather than done in this pass since it's additive and doesn't block the acceptance gate's own ten criteria.
00. **`resume_from_budget_extension` does not re-verify live GitHub authorization state before resuming.** A budget-exhausted run already passed `check_before_execution`'s live re-check right up until it became `BLOCKED`, but time passes while an operator notices and extends it — in principle the issue's label or content could change in that window. Not newly solved here because no part of this plane has a real live-GitHub-state-fetch implementation yet (`CTRL-RUN-019`, blocked on provisioning the controller's own bot token since M0) — `resume_from_budget_extension` is exactly as live-unchecked as every other already-authorized resumption path in this codebase, not a new gap this milestone introduces. Revisit once `CTRL-RUN-019` lands: the natural fix is for the CLI's `resume`/`budget extend` commands to fetch and pass a `LiveIssueState` through to a `check_before_execution` call before `resume_from_budget_extension`, the same boundary every other EXECUTING-phase call already re-checks against.
0. ✅ **RESOLVED (was listed here as unmitigated; a follow-up review asked whether it was actually a genuine enforcement gap, and live verification confirmed it was).** The real Bifrost write-visibility lag meant a second dispatch, checked while the first's usage was still invisible, could be authorized against an artificially-low reconciled total — demonstrated live, not just reasoned about: reconciliation read `0` tokens immediately after a real dispatch, and an unmitigated preflight check against a budget chosen to isolate the effect would have wrongly allowed the next call. **Fixed** with `reserve_pending_usage`/`clear_pending_reservation`/`count_usage_events` (`CTRL-RUN-036..038`): a persisted, per-run reservation set to the dispatching profile's worst-case size immediately before each real call, added on top of reconciled usage in `check_preflight_limits` until a new `usage_events` row confirms it or a generous timeout (`RESERVATION_TIMEOUT_SECONDS=120`, well beyond the ~5-6s measured lag) elapses. No new accounting service or external dependency — persistent state on the existing `runs` row, correlated implicitly by "at most one attempt in flight per run" rather than by Bifrost's own opaque log-row identifier (which the controller doesn't know before dispatch). Live-verified with a deliberately isolating budget value (`2 * worst_case - 1`) that neither the reconciled total nor the worst-case-next-call term alone would trip — only the reservation's real, necessary contribution does. See `docs/controller-property-register.md` CTRL-PROP-025.

   **A related, smaller finding addressed in the same pass:** an independent review asked whether budget-extension/resumption safety was "merely a preliminary state check" (TOCTOU-vulnerable under true concurrent invocation) rather than genuinely race-safe. It was: two processes racing the same run could both pass the earlier `_require_state`/precondition reads before either wrote. Fixed by extending `run_ledger.transition` with an opt-in `expected_from_state` compare-and-swap (atomic `UPDATE ... WHERE state = ?`), used only by `resume_from_budget_extension`; every other of the 15+ existing `transition()` callers is unaffected. A `PRAGMA busy_timeout` was added to `_connect` so a genuinely concurrent OS-level writer sees a clean `InvalidTransitionError` rather than a raw lock-contention crash. See CTRL-PROP-026.
1. **Per-subtask budgets under a `parent_run_id`.** The column exists (M4G.8) and is threaded through `usage_events`' schema shape conceptually, but no code reads or enforces "a child's usage counts against its parent's budget" — that's M5 delegation logic, explicitly out of scope here.
2. **A `modok-controller budget list` command showing every run's usage across a project.** Only `show`/`extend`/`pause`/`resume` for a single `run_id` are built — an aggregate view wasn't asked for and isn't needed by this milestone's acceptance gate.

## Future reuse: OODA execution design

This milestone's accounting/circuit-breaker substrate (resource profiles, `usage_events`/reconciliation, `check_preflight_limits`/`check_retrieval_limits`, the operator control surface) is intended to be **reused, not duplicated**, by MODOK's forthcoming OODA-loop execution design. A future OODA controller should consume this milestone's budgets/accounting/circuit-breakers as its own resource-governance layer rather than growing a second, parallel loop-governance subsystem with its own notion of budgets, usage accounting, or operator controls. Whatever OODA-specific concerns exist (observe/orient/decide/act loop structure, loop-level progress signals) are a layer on top of this substrate, not a replacement for it. Recorded here, and in `MODOK-Evolution-Plan.md`'s M4G section, so a future session designing OODA execution starts from "extend M4G" rather than rediscovering the same budget/accounting questions independently.

## References

- `docs/adr/0016-cognitive-resource-governance.md` — the HLD-level decisions this LLD implements, including the LLD-phase correction to Decisions 1 and 2
- `docs/llds/ctrl-run-ledger.md` (M1.3) — `TRANSITIONS`, `check_before_execution`, leases; the documented-but-dormant resumption gap this milestone narrowly closes for one specific cause
- `docs/llds/ctrl-context-retrieval.md` (M4C) — the independent-counter, fail-closed-to-`BLOCKED` pattern this milestone generalizes
- `docs/llds/ctrl-policy-config.md` (M1.1) — `policy.toml`, `ProjectPolicy`, extended here with `ResourceProfile`
- `docs/llds/ctrl-execution.md` (M4.4) — `run_executing_step`, whose scattered checks move into `resource_guard`
- `docs/llds/ctrl-orchestrator.md` (M1/M4.4) — `_advance_run`, gains lease wiring and a `resource_guard_fn` call
- `docs/llds/llm-gateway.md` (M4D-R) — Bifrost correlation headers and `logs.db` column mapping this milestone reconciles against
- `docs/llds/ctrl-github-reporter.md` (M1.5) — `publish_milestone`, reused unchanged for budget-extension/exhaustion confirmation comments
- `docs/controller-property-register.md` — CTRL-PROP-005 (operator-only authorization, extended to budget extensions), CTRL-PROP-008 (concurrency, now actually wired), CTRL-PROP-017 (pointer-first, `usage_events`/`budget_extensions` hold no content), CTRL-PROP-018 (gateway fail-closed, extended by CTRL-PROP-021), CTRL-PROP-020..023 (new this milestone)
