# Controller: Bounded Iterative Context Retrieval (M4C)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4C. Extends M4.4's `run_executing_step`: a worker's `completion_status="needs_more_context"` response retrieves bounded, authorized evidence through an existing read-only capability and resumes, rather than transitioning straight to `BLOCKED`. Architectural choice recorded in `docs/adr/0015-bounded-iterative-context-retrieval.md`.*

## Context and Design Philosophy

M4.4 built `request_followup_context` (M3.6) and then deliberately didn't wire it into the execution path — `needs_more_context` escalated to `BLOCKED` unconditionally, a documented scope limit, not an oversight (`docs/llds/ctrl-execution.md` § Open Questions). M4C closes that gap.

**Reuse, not a new mechanism.** The resumption itself is the existing `RETRY_WAIT -> EXECUTING` edge a repair-retry already uses (ADR-0015) — no new `run_ledger` state, no new `TRANSITIONS` edge, no in-process loop. What's new is narrowly scoped: (1) a dispatcher that resolves a worker's retrieval request through an already-registered read-only capability, (2) two small, independent pieces of durable state — a retrieval-iteration counter and a pointer-only activity record — and (3) three independently configurable bounds (iterations, context size, wall-clock time) that fail closed to `BLOCKED`.

**`context_retrieval_count` is independent of `retry_count`, by construction, not by convention.** A repair-retry (invalid diff, failed apply, failed test) and a context-retrieval both resume through `RETRY_WAIT`, but only a repair-retry increments `retry_count`/counts against `MAX_REPAIR_ATTEMPTS` — a context-retrieval increments its own counter instead. Without this split, a worker that legitimately needs context twice before it needs zero repairs would exhaust `MAX_REPAIR_ATTEMPTS=2` on retrieval alone, even though the requirements ask for retrieval iterations to be their own configurable budget, not folded into the repair budget. `StepResult` gains `counts_as_repair_attempt: bool = True` (default preserves every existing call site's behavior unchanged); `_advance_run`'s generic "retry" branch increments `retry_count` only when this is `True`.

**Retrieved content is always re-read fresh, never cached as content in durable state.** `context_retrievals` records only the request, the capability used, the outcome, and a byte count (CTRL-PROP-017) — never an excerpt. On each resumed `EXECUTING` attempt, the controller re-resolves every previously-*resolved* request from `repo_path` — the same shared, read-only checkout `compile_context_fn` already reads every reference from in this function (not the isolated per-run worktree the validated patch is later applied into) — rather than replaying stored text. This is the same discipline `request_followup_context` already uses for a single request, now applied across however many accumulate. (This inherits an existing M4.4 property unchanged by M4C: `repo_path` reflects the shared checkout's live `HEAD` at each call, which is why `compile_context` recomputes `pinned_commit` from it every attempt rather than trusting a stored value — a pre-existing characteristic of this function, not something this milestone introduces or needs to correct.)

**Retrieval requests reuse the existing `requested_path` field with a small, backward-compatible grammar.** No new required field on `PatchProposal`/the worker-facing JSON contract. A bare string (today's only form) resolves via `read_file`, unchanged. A `feature:<slug>` or `module:<slug>` prefix resolves via `lid_recall`, letting a worker navigate to a feature/module's LID record (the Evolution Plan's own M4C.5 requirement) without inventing a second request channel. Any other string — including a malformed or unrecognized prefix — falls through to the bare-file-path interpretation, which already fails closed (file-not-found, or a caught `PathEscapeError`) rather than needing a separate "unknown request" error path.

**A retrieved reference is read-only evidence; it never becomes a writable path.** `_allowed_paths_from` is computed from `compile_context`'s own references, exactly as M4.4 left it (`CTRL-EXEC-002`, unchanged) — *before* retrieved references are appended. A worker can therefore read a retrieved file to correctly understand or modify an already-allowed one, but cannot expand its own write authority simply by asking for a new path. This is deliberately conservative: write authority comes from what `compile_context`'s LID-backed ladder determined relevant, never from an arbitrary model-issued request.

**Appended, never reordered.** Accumulated retrieved references are appended to `compile_context`'s own output, in the order they were first requested, every resumed attempt. The packet's prefix — objective, acceptance criteria, allowed paths, and the originally-compiled references — stays byte-for-byte identical across attempts for the same run; only the suffix grows. This is what M4C.4 ("prefix-cache-friendly") actually means at the code level: nothing upstream of the first retrieved reference is ever re-ordered or re-worded between calls.

**Fail closed on every bound, independently.** Exhausting the retrieval-iteration count, the work-packet token budget, or the run's wall-clock execution time all produce `StepResult(outcome="blocked", ...)` with a bound-specific reason — never an uncaught exception, never a silent expansion past the bound. Inference-consumption is bounded by reuse, not a new counter: the diagnostic-plane gateway's own budget/accounting enforcement (CTRL-PROP-018) and the pre-existing `MAX_REPAIR_ATTEMPTS` ceiling together already bound total worker calls for a run; M4C adds `MAX_CONTEXT_RETRIEVALS` as the analogous ceiling for the calls retrieval specifically adds, rather than building a third, separate token/cost meter.

## Data Model

Two additions to the run ledger's SQLite schema (`controller/src/modok_controller/run_ledger.py`), both additive and both migrated idempotently (see § Schema Migration):

```sql
-- existing `runs` table gains two columns
ALTER TABLE runs ADD COLUMN context_retrieval_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN execution_started_at TEXT;  -- NULL until first AUTHORIZED->EXECUTING transition

-- new table, pointers only (CTRL-PROP-017) -- never an excerpt, never file/LID content
CREATE TABLE IF NOT EXISTS context_retrievals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    requested_reference TEXT NOT NULL,   -- the raw request string, e.g. "src/foo.py" or "feature:auth"
    capability_used TEXT NOT NULL,       -- "read_file" | "lid_recall"
    outcome TEXT NOT NULL,               -- "resolved" | "stale" | "unresolved" | "rejected" | "duplicate"
    byte_size INTEGER NOT NULL DEFAULT 0,
    retrieved_at TEXT NOT NULL
)
```

`execution_started_at` is set once, at the first `AUTHORIZED -> EXECUTING` transition (`check_before_execution`) — not at `RECEIVED`, which would fold in whatever wall-clock time authorization itself took (poll-cycle latency, human label-adding delay), and not recomputed on every `RETRY_WAIT -> EXECUTING` re-entry, which would reset the clock on every repair/retrieval and defeat the bound entirely.

### Schema migration

`ALTER TABLE ... ADD COLUMN` runs idempotently inside `_connect()`: a `PRAGMA table_info(runs)` check before every connection decides whether either column is already present (a fresh database's `CREATE TABLE IF NOT EXISTS` already declares both, so this is a no-op there) versus an existing, already-populated database predating M4C. Only in the latter case does it run the `ALTER TABLE` — and only then, first takes a file-copy backup (`<db_path>.pre-m4c.bak`, not overwritten if it already exists from a prior run) per ADR-0003's "a snapshot is taken explicitly before any schema migration." `context_retrievals` is a brand-new table — `CREATE TABLE IF NOT EXISTS` alone is sufficient and safe; no pre-existing data is at risk, so no backup gate applies to it.

## Module Layout

```python
# context_compiler.py -- new retrieval dispatcher, alongside request_followup_context

@dataclass(frozen=True)
class RetrievalOutcome:
    reference: ContextReference | None   # None when rejected before any capability call
    capability_used: str                 # "read_file" | "lid_recall"
    outcome: str                         # "resolved" | "stale" | "unresolved" | "rejected"

def resolve_retrieval_request(
    requested: str,
    project_slug: str,
    repo_path: Path,
    *,
    read_file_fn: Callable[..., CapabilityResult] = read_file,
    lid_recall_fn: Callable[..., CapabilityResult] = lid_recall,
) -> RetrievalOutcome:
    """Dispatches `requested` to the capability its prefix names
    ("feature:<slug>" / "module:<slug>" -> lid_recall; anything else ->
    read_file, the existing bare-path behavior, unchanged). Never raises:
    a PathEscapeError from read_file's own path_safety check is caught
    here and turned into outcome="rejected" -- the one case this
    function itself, rather than read_file, must guard, because read_file
    already lets PathEscapeError propagate to ITS caller by design
    (CTRL-RO-006's existing contract) and this is the first caller that
    must not let it become an uncaught exception."""
```

```python
# execution.py -- run_executing_step additions

MAX_CONTEXT_RETRIEVALS: int = 3
MAX_EXECUTION_WALLCLOCK_SECONDS: int = 1800  # 30 minutes; see Decisions

@dataclass(frozen=True)
class StepResult:
    outcome: str
    reason: str
    changed_paths: tuple[str, ...] = ()
    commands_executed: tuple[str, ...] = ()
    diff: str = ""
    counts_as_repair_attempt: bool = True   # NEW -- False only for a needs_more_context retry
```

`run_executing_step`'s new sequence, inserted around the existing M4.4 flow:

1. **Wall-clock check, first.** If `execution_started_at` is set and `now - execution_started_at > MAX_EXECUTION_WALLCLOCK_SECONDS`: `StepResult(outcome="blocked", reason="execution wall-clock budget exceeded")`. Cheapest check, no capability calls yet.
2. **Compile context** (unchanged), then **append accumulated retrievals**: load every `context_retrievals` row for this `run_id` with `outcome="resolved"`, in `id` order (first-requested-first), re-resolve each via `resolve_retrieval_request` against `repo_path` (the same shared checkout `compile_context_fn` was just called against, not the isolated worktree), and append the resulting references to `compiled.references` — never reordering the originally-compiled references ahead of them.
3. **Pack the work packet**, now wrapped: `WorkPacketTooLargeError` (the required-reference case — an accumulated retrieval that no longer fits) maps to `StepResult(outcome="blocked", reason="context size budget exceeded: ...")` instead of propagating uncaught.
4. Invoke worker, parse proposal — unchanged.
5. On `completion_status == "needs_more_context"`:
   - If `run["context_retrieval_count"] >= MAX_CONTEXT_RETRIEVALS`: `StepResult(outcome="blocked", reason="context-retrieval budget exhausted (...)")`.
   - Otherwise: call `resolve_retrieval_request(proposal.requested_path, ...)`; record a `context_retrievals` row (outcome `"duplicate"` specifically when the resolved path already appears among `compiled.references` or an already-recorded retrieval for this run — still consumes the budget, so a worker that keeps asking for the same thing it already has cannot loop unboundedly for free); increment `context_retrieval_count`; return `StepResult(outcome="retry", reason=..., counts_as_repair_attempt=False)`.
6. On `"complete"`/`"blocked"`: unchanged.

`orchestrator._advance_run`'s existing generic retry branch:

```python
if exec_result.outcome == "retry":
    if exec_result.counts_as_repair_attempt:
        increment_retry_count(run_id, path=path)
    transition(run_id, "RETRY_WAIT", reason=exec_result.reason, path=path)
    return
```

The only change here is the new conditional around `increment_retry_count` — `RETRY_WAIT`'s own transition is unconditional either way, exactly as M4.4 left it.

`run_ledger.py` gains: `increment_context_retrieval_count`, `record_context_retrieval`, `load_context_retrievals` (mirroring `increment_retry_count`'s existing read-modify-write pattern), and `execution_started_at` being set inside `check_before_execution`'s existing `AUTHORIZED -> EXECUTING` branch.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Resumption mechanism | Existing `RETRY_WAIT -> EXECUTING` edge | New `RETRIEVING` state; in-process bounded loop | Operator-selected at the HLD review; see ADR-0015 |
| Retrieval budget vs. repair budget | Independent counters (`context_retrieval_count`/`MAX_CONTEXT_RETRIEVALS`, separate from `retry_count`/`MAX_REPAIR_ATTEMPTS`); a context-retrieval retry does not increment `retry_count` | Share one counter (context-retrieval retries also increment `retry_count`) | Sharing one counter would let `MAX_REPAIR_ATTEMPTS=2` silently cap retrieval iterations too, contradicting the requirement that retrieval iterations be their own configurable bound |
| Retrieval request format | Reuse `requested_path` with an optional `feature:`/`module:` prefix | A new structured `{"kind", "value"}` field on `PatchProposal` | No change to the required JSON contract; a small local model already reliably produces a bare string today (M4.6's benchmark), and a prefix is a strictly easier generation target than a nested object |
| Where budgets live | Module-level constants (`MAX_CONTEXT_RETRIEVALS`, `MAX_EXECUTION_WALLCLOCK_SECONDS`), matching `MAX_REPAIR_ATTEMPTS`'s existing precedent | A new per-project field on `ProjectPolicy`; a new config file/section | Consistent with how `MAX_REPAIR_ATTEMPTS`/`TOKEN_BUDGET` are already "configurable" in this codebase (named constants, overridable the same way tests already override them) — no new configuration system. Revisit if a concrete project ever needs a different bound than another. |
| Inference-consumption bound | Reuse `MAX_REPAIR_ATTEMPTS` + `MAX_CONTEXT_RETRIEVALS` together, plus the diagnostic-plane gateway's own budget enforcement (CTRL-PROP-018) | A new token/cost meter owned by the controller | The gateway already fails closed on budget/accounting failure; a second, duplicate meter in the controller would be the "unnecessary infrastructure dependency" the milestone's scope explicitly excludes |
| Wall-clock reference point | `execution_started_at`, set once at the first `AUTHORIZED -> EXECUTING` transition | `created_at` (set at `RECEIVED`); recomputed at every `RETRY_WAIT -> EXECUTING` re-entry | `created_at` would fold in authorization-gate wait time unrelated to execution; recomputing at every re-entry would reset the clock on every repair/retrieval and never actually bound anything |
| Content caching across resumed attempts | Re-resolve every accumulated retrieval fresh from the repo on each attempt; store only pointers in `context_retrievals` | Store the resolved excerpt alongside the pointer, for efficiency | Storing content in the run ledger violates the pointer-first invariant (CTRL-PROP-017) this plane already holds as a falsifiable Success Metric; re-resolving is cheap (the same worktree, already pinned) and was already `request_followup_context`'s own chosen discipline for a single request |
| Duplicate/repeated requests | Still consume one `context_retrieval_count` unit, recorded with `outcome="duplicate"`, never silently a free no-op | Detect and refuse to re-count, giving unlimited free re-requests of the same reference | An unlimited free action would let a stuck worker loop on the same request indefinitely without ever reaching a terminal outcome — exactly the "budget exhaustion" and "repeated requests" behavior the acceptance gate requires tests for |
| Unrecognized/malformed retrieval requests | Fall through to the bare-file-path interpretation, which already fails closed (not-found or caught `PathEscapeError`) | A distinct "malformed request" rejection branch with its own validation | One fewer error path to get wrong; `read_file`'s existing failure modes already cover "this isn't a real path" without new code, and the worker still sees an explicit unresolved/rejected outcome either way |
| Write authority over a retrieved reference | Never granted — `allowed_paths` stays derived from `compile_context`'s own references only, computed before retrieved references are appended | Add a resolved retrieval to `allowed_paths` too, letting a worker edit what it asked for | A worker could otherwise expand its own write authority just by requesting a new path; the acceptance gate's own fixture only needs retrieval as read-only evidence supporting an edit to an already-allowed file, not a new editable one |

## Open Questions & Future Decisions

### Resolved
1. ✅ A requested reference's `feature:`/`module:` prefix is matched exactly (`CTRL-RETR-001`) and takes precedence over a bare-path interpretation — a real repository file literally named `feature:something` (legal on macOS/Linux, colon-in-filename) would be misrouted to `lid_recall` rather than `read_file`. Accepted: this codebase (and every project MODOK currently targets) has no such filenames, the worker-facing system prompt will document the prefix as reserved, and the failure mode if it ever happened is a clean `outcome="unresolved"` (not a crash or a security issue) — not worth a structured-field schema change to close.
2. ✅ Re-resolving accumulated retrievals against `repo_path`'s live `HEAD` (see above) means a retrieval that resolved on attempt 1 could, in principle, resolve differently (or fail) on attempt 3 if the shared checkout's `HEAD` moved between orchestrator cycles. This is an existing M4.4 characteristic of `compile_context_fn` itself, not new to M4C, and is already bounded by the authorization gate's own re-check at every `EXECUTING` boundary (`check_before_execution`, ADR-0009): a content-hash mismatch against `pinned_content_hash` blocks the run before `run_executing_step` is even called, regardless of which reference would have been affected.

### Deferred
1. **`text_search` as a worker-requestable capability.** Only `read_file` (bare path) and `lid_recall` (`feature:`/`module:` prefix) are requestable this milestone — `text_search` needs a regex pattern, not a single named reference, and isn't exercised by this milestone's acceptance-gate fixture. Revisit if a concrete fixture needs a worker to search rather than name a specific reference.
2. **Per-project retrieval/wall-clock budgets.** Module-level constants for now (see Decisions table); revisit if M5's task decomposition or a second enrolled project needs project-specific values.
3. **`quine_retrieve` re-invocation.** Not offered as a retrieval target — it takes only `(project_slug, ticket_id)`, already called once per run at `compile_context`'s rung 1, and re-calling it with the same arguments would never return new information.

## References

- `docs/adr/0015-bounded-iterative-context-retrieval.md` — the HLD-level decision this LLD implements
- `docs/llds/ctrl-execution.md` (M4.4) — `run_executing_step`, the module this LLD extends; its own Open Questions named this exact gap
- `docs/llds/ctrl-context-compiler.md` (M3.4/M3.6) — `compile_context`/`request_followup_context`, this LLD's direct inputs
- `docs/llds/ctrl-work-packet.md` (M3.5) — `WorkPacketTooLargeError`, now caught here rather than left to propagate
- `docs/llds/ctrl-run-ledger.md` (M1.3) — `RETRY_WAIT`/`retry_count`/`check_before_execution`, extended here with a second independent counter and a pointer-only activity table, no new state
- `docs/llds/ctrl-readonly-capabilities.md` (M2.2) — `read_file`/`lid_recall`, the two capabilities retrieval dispatches to
- `docs/controller-property-register.md` — CTRL-PROP-012 (path containment), CTRL-PROP-016 (closed capability registry), CTRL-PROP-017 (pointer-first), CTRL-PROP-018 (gateway fail-closed budget enforcement), all relied on unchanged; CTRL-PROP-019 added for this milestone's own budget-exhaustion-fails-closed claim
