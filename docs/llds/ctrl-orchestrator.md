# Controller: Orchestrator (M1.4)

*Execution Controller plane. Ties M1.2b (candidate events) and M1.3 (run ledger) into one resumable cycle, proving the state machine end-to-end against synthetic fixture data — never `stagehand` — per `docs/controller-high-level-design.md § Pilot and rollout sequencing`.*

## Context and Design Philosophy

M1 has "no AI" (`MODOK-Evolution-Plan.md` § M1 goal) and no capability registry yet (M2). So "run a deterministic no-op job" means exactly that: for every admitted candidate, create a run, authorize it, pass the execution gate, and walk it through `EXECUTING → VERIFYING → REVIEW_READY → COMPLETED` with no actual work performed at any step — there is nothing to do yet, and this milestone's job is to prove the *mechanism* (resumability, idempotency, no duplicate side effects) works before M2 gives it anything real to execute.

**"Isolated fixture," concretely:** since the controller has no live GitHub API access yet (M1.3's `LiveIssueState` is injected, not fetched — see that LLD), "isolated fixture" for M1.4 means synthetic, in-process journal and live-state data, not a literal second GitHub repository. This is consistent with, not a shortcut around, the pilot-sequencing requirement: the mechanism must be proven against something disposable and synthetic before it is ever pointed at a real repository at all, and a real repository isn't reachable yet regardless.

## Module Layout

```
controller/src/modok_controller/orchestrator.py
    run_cycle(project_slug, policy, *, modok_call, live_state_fetch, path=None) -> CycleResult
    _advance_run(run_id, policy, live_state_fetch, path) -> None   # internal
```

```python
@dataclass(frozen=True)
class CycleResult:
    completed: list[str]
    blocked: list[str]
    rejected: list[str]
    needs_reconciliation: bool
```

### `run_cycle` — one full pass

1. `consume_once` (M1.2b) — pulls new journal entries into `candidate_events`. If it reports `needs_reconciliation`, that's carried into the result; the cycle still proceeds with whatever candidates already exist.
2. For every row `candidates_for_project(project_slug)` returns: `create_run_from_candidate` (idempotent — a no-op if the run already exists) then `_advance_run`.
3. `_advance_run` drives a run forward from **wherever it currently is** — not just from `RECEIVED` — so a run resumed after a crash continues from its last committed state rather than being skipped or restarted from scratch. A run already in a terminal state (`TERMINAL_STATES`) is a no-op.

This is the actual mechanism the crash/restart requirement depends on: `run_cycle` can be called repeatedly, at any point, after any crash, and it always drives every non-terminal run exactly one step closer to done, never re-doing a step already committed and never silently abandoning a run partway through.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Resume granularity | Resume from current `state`, re-checking from there | Track a separate "resume point" field | The run's own `state` column already *is* the resume point — a second field would just be a second place for the two to disagree after a bug. |
| No-op execution step | `EXECUTING → VERIFYING` directly, no capability call | Build a placeholder capability call | M2 doesn't exist yet; a placeholder capability would be either a no-op pretending to be something, or scope creep into M2's actual design before M2 has been reviewed. |
| Fixture data shape | In-process synthetic journal entries + `LiveIssueState`, no real repo | Stand up an actual disposable GitHub repo | Not reachable yet — M1.3 has no live GitHub fetch built (blocked on the bot-token question); proving the mechanism against synthetic data is both honest about current capability and sufficient to prove what M1.4 actually claims to prove. |

## References

- `docs/llds/ctrl-candidate-events.md`, `docs/llds/ctrl-run-ledger.md`
- `docs/controller-high-level-design.md` § Pilot and rollout sequencing
