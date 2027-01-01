# ADR-0015: Bounded iterative context retrieval resumes through the existing RETRY_WAIT edge

Status: Accepted
Date: 2027-01-01

## Context

`run_executing_step` (M4.4, `controller/src/modok_controller/execution.py`) treats a worker's `completion_status="needs_more_context"` response identically to `"blocked"`: it transitions the run straight to the terminal `BLOCKED` state, even though `request_followup_context` (M3.6, `context_compiler.py`) already resolves exactly one additional path through the existing `read_file` capability and was built for exactly this purpose — `execution.py`'s own docstring and `docs/llds/ctrl-execution.md`'s Open Questions both name this as a deliberately deferred item, not an oversight.

M4C (`MODOK-Evolution-Plan.md` § M4C, tracked in #57) closes this gap: on `needs_more_context`, retrieve the requested evidence through an existing, authorized, read-only capability and resume inference, rather than blocking — while adding configurable, independent bounds (retrieval iterations, context size, wall-clock time) and never losing or duplicating a retrieval across a crash/restart.

Three mechanisms for the resumption itself were reviewed with the operator (HLD-level option review, per this project's Linked-Intent Development methodology):

1. **Reuse the existing `RETRY_WAIT -> EXECUTING` edge** (`run_ledger.TRANSITIONS`), adding a new bounded counter and a new pointer-only activity table, but no new state.
2. **Add a dedicated `RETRIEVING` state**, distinct from `RETRY_WAIT`, with its own edge and counter.
3. **An in-process bounded loop inside one `run_executing_step` call**, never leaving `EXECUTING`, persisting nothing until a final outcome.

## Decision

**Option 1.** A `needs_more_context` response that is honored (budget not yet exhausted, requested reference resolves through an existing capability) produces `StepResult(outcome="retry", ...)` — the same outcome channel a repair-retry already uses — and is resumed through the existing `RETRY_WAIT -> EXECUTING` edge, with no change to `run_ledger.ALL_STATES` or `TRANSITIONS`.

Two new pieces of durable state, both pointer-only (ADR-0007):

- `runs.context_retrieval_count` — a new column, independent of `retry_count`, bounded by a new configurable `MAX_CONTEXT_RETRIEVALS`. A repair-retry and a context-retrieval both still increment the pre-existing `retry_count` too (it remains the outer, coarser bound on total attempts/inference calls for the run), but only a context-retrieval increments this new, separate, named counter — the distinction the operator's requirements asked for ("configurable limits on retrieval iterations" as its own knob, not folded into the repair-attempt budget).
- A new `context_retrievals` table (`run_id`, `requested_reference`, `capability_used`, `outcome` [`resolved`/`stale`/`unresolved`/`rejected`], `byte_size`, `retrieved_at`) — pointers and status only, mirroring exactly what CTRL-PROP-017 already requires of every capability result persisted anywhere in this plane. This is the "execution ledger" record the requirements ask for; it is additive to, not a replacement for, `run_transitions`.

The accumulated *reference pointers* needed to resume (which paths/LID nodes were already retrieved, so the next `EXECUTING` attempt's `WorkPacket` can re-resolve and append them rather than re-running the whole compilation ladder and rather than losing them on a crash) are read back from this same table — never from an in-memory list that a crashed process would lose.

## Alternatives considered

- **A dedicated `RETRIEVING` state (Option 2).** Gives cleaner ledger-level observability (a run's state column alone would distinguish "fetching evidence" from "repairing a bad patch"), at the cost of a real change to the run-ledger state machine itself — new `TRANSITIONS` edges, a new terminal-state interaction to re-verify, a wider diff across `run_ledger.py`'s own test suite. The operator selected Option 1 specifically to keep this milestone's footprint to "extend the existing executor," not "add a new state to the core state machine"; the new `context_retrievals` table gives the same observability (which runs needed retrieval vs. repair, and how many times) without that cost. Revisit if M5's task-decomposition work (which already anticipates "estimated context" per subtask, `MODOK-Evolution-Plan.md` M5.3) later needs retrieval to be independently schedulable/cancellable in a way `RETRY_WAIT` can't express.
- **An in-process bounded loop (Option 3).** Rejected — contradicts the operator's explicit "persistent, resumable execution state" requirement and the architectural rationale `execution.py` already states for preferring `RETRY_WAIT` over an internal loop: a crashed controller process mid-loop would silently lose every retrieved reference and the iteration count, re-starting the attempt from zero rather than resuming it.

## Consequences

- No change to `run_ledger.ALL_STATES`/`TRANSITIONS`; the existing resumability/idempotency tests for `RETRY_WAIT -> EXECUTING` continue to cover the state-machine mechanics this milestone reuses; M4C's own tests add coverage for the new counter and table specifically, not for the transition edge itself.
- `retry_count` remains the outer/coarser attempt bound (already enforced at `MAX_REPAIR_ATTEMPTS` in `orchestrator._advance_run`); `context_retrieval_count`/`MAX_CONTEXT_RETRIEVALS` is a narrower, independent sub-budget checked inside `run_executing_step` before a `needs_more_context` request is honored. A run can therefore exhaust either bound first, and which one fired is recorded in `blocked_reason`.
- The run ledger's pointer-first invariant (CTRL-PROP-017, and the HLD's own falsifiable Success Metric on this point) is preserved by construction: `context_retrievals` never stores retrieved file/LID content, only the reference and outcome; the content itself lives only in the transient `WorkPacket` for that attempt, exactly like every other reference `compile_context` already resolves.
- A crash between a retrieval being recorded and the next `EXECUTING` attempt resuming loses nothing: the next `run_cycle` call finds the run still at `RETRY_WAIT` (or `EXECUTING`, depending on exactly where the crash landed — both already resumable per M1), re-reads `context_retrievals` for this `run_id`, and proceeds without re-requesting or duplicating that retrieval.
