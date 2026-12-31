# Controller: Execution & Verification (M4.4)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4.4: "Apply validated patches in a run worktree; run relevant tests and repository policy checks. Limit repair attempts. On missing context, request bounded evidence or escalate, rather than expanding blindly."*

## Context and Design Philosophy

M1 built the Run Ledger's full state machine (`RECEIVED → AUTHORIZED → EXECUTING → VERIFYING → REVIEW_READY → COMPLETED`, with `RETRY_WAIT`/`FAILED`/`BLOCKED`/`CANCELLED` branches) and proved it with the `EXECUTING`/`VERIFYING` bodies as deterministic no-ops. M4.4's entire job is to give those two bodies real work — `modok_controller.execution` — without touching the state machine itself: no new edge in `TRANSITIONS` was needed (confirmed by direct inspection before writing any of this), because M1 already forward-declared every edge M4.4 needs, including `RETRY_WAIT`.

**One orchestrator call does at most one attempt, on purpose.** A repair loop living entirely inside one Python call (retry-until-success-or-exhausted, all in one process) would mean a crashed or killed process loses all memory of how many attempts it already made. Routing repairs through `RETRY_WAIT` instead means every attempt is a committed, durable Run Ledger transition — "resumable, idempotent, no duplicate side effects," the exact property M1's own tests were written to prove, now actually exercised under M4's real workload instead of a no-op standing in for it.

**`RETRY_WAIT → EXECUTING` is a deliberate pause, not a same-call continuation.** `_advance_run` transitions `RETRY_WAIT` to `EXECUTING` and returns immediately — the retried attempt itself happens on the *next* orchestrator call. This gives natural spacing between repair attempts tied to real wall-clock time between scheduled cycles, with no sleep/timer logic of its own needed.

**The worktree persists across repair attempts; it is reset, not recreated.** `create_worktree`'s own concurrency ceiling (`CTRL-WT-004`) would make a second `create_worktree` call for the same run look like a second concurrent run. `worktree_exists`/`reset_worktree`/`worktree_handle_for` (new, small additions to `worktree.py`) let a repair attempt reuse the same worktree directory, discarding whatever the previous (failed) attempt left behind via `git reset --hard <base_sha> && git clean -fd`, rather than tearing it down and rebuilding it.

**`needs_more_context` escalates to `BLOCKED` this milestone — a deliberate, documented scope limit, not an oversight.** The Evolution Plan names two acceptable responses to missing context: "request bounded evidence or escalate." M3.6 already built the bounded-evidence mechanism (`request_followup_context`, resolving exactly one additional path). Wiring it into an automatic retry here would require persisting an *updated* `WorkPacket` (with the new reference and an expanded `allowed_paths`) across orchestrator calls — real, legitimate future work, but not justified by anything this milestone's fixtures exercise. Escalating is equally valid per the Evolution Plan's own wording, and it is what M4.4 actually does: `BLOCKED`, with the requested path recorded in the reason, for a human to see.

**Allowed paths are derived from what the ladder actually resolved, not declared separately.** `_allowed_paths_from(compiled)` is the full set of `code`/`test`-kind references `compile_context` resolved with `status="resolved"`. This is a simple, safe policy: *the model may only modify files it was actually shown.* No separate allow-list configuration is needed, and it composes correctly with `patch_proposal.py`'s own independent allowed-paths check (M4.3) and `apply_patch`'s third, independent re-check (M4.4) — three layers checking the same invariant from three different modules, deliberately redundant rather than trusting a single validation point.

## Module Layout

```python
# execution.py
MAX_REPAIR_ATTEMPTS: int = 2

@dataclass(frozen=True)
class StepResult:
    outcome: str  # "advance" | "retry" | "blocked" | "failed"
    reason: str
    changed_paths: tuple[str, ...] = ()
    commands_executed: tuple[str, ...] = ()
    diff: str = ""

def run_executing_step(run: dict, repo_path: Path, **injectable_fns) -> StepResult: ...
def run_verifying_step(run: dict, **injectable_fns) -> StepResult: ...
```

`run_executing_step`: compile context → derive allowed paths → pack a `WorkPacket` (persisted pointer-first, M3.5) → create-or-reuse the run's worktree → invoke the worker → validate the proposal (M4.3) → on `"complete"`, apply the patch (M4.4's `apply_patch` capability). Every one of these is independently injectable (same DI convention as `orchestrator.py`'s `modok_call`/`live_state_fetch`), so this module's own tests need no real git repo, worktree, or model call — those are `test_patch_apply.py`/`test_worktree.py`/`test_llm_gateway_real_omlx.py`'s jobs respectively.

`run_verifying_step`: runs the one verification command declared in the `WorkPacket` (`pytest`, via the existing `run_approved_command` capability from M2.4) against the worktree `run_executing_step` already applied a patch into.

**`orchestrator.py`'s new wiring**, replacing the M1 no-op bodies:

```python
if state == "RETRY_WAIT":
    transition(run_id, "EXECUTING", reason="retrying", path=path)
    return

if state == "EXECUTING":
    ...
    if policy.local_repo_path is None:
        block_run(run_id, "no local_repo_path configured for this project", path=path)
        return
    if run["retry_count"] >= MAX_REPAIR_ATTEMPTS:
        fail_run(run_id, "exhausted repair attempts without a passing patch", path=path)
        _cleanup_run_worktree(run, policy, path=path)
        return
    exec_result = run_executing_step_fn(run, policy.local_repo_path, db_path=path)
    # advance -> VERIFYING; retry -> RETRY_WAIT (+increment_retry_count); blocked -> BLOCKED (+cleanup)

if state == "VERIFYING":
    verify_result = run_verifying_step_fn(run)
    # advance -> REVIEW_READY; retry (budget remaining) -> RETRY_WAIT; retry (exhausted) -> FAILED (+cleanup)

if state == "REVIEW_READY":
    transition(run_id, "COMPLETED", path=path)
    _cleanup_run_worktree(run, policy, path=path)
```

**`policy.local_repo_path` is a new, optional `ProjectPolicy` field (`None` by default).** A project with no local checkout path configured cannot reach `EXECUTING`'s real work at all — a deliberate extra safety rail layered on top of "production execution stays disabled pending #45," not a gap to fill in eagerly. Setting it is itself the opt-in that makes real execution possible for a given project.

**`run_ledger.py` gains three small additions**: `block_run`/`fail_run` (mirroring the existing `_reject` helper's pattern — set `blocked_reason`, then `transition`) and `increment_retry_count` (read-modify-write on the already-existing `retry_count` column, which M1 declared but nothing used until now).

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Repair loop structure | One attempt per orchestrator call, resumed via the existing `RETRY_WAIT` state | An internal while-loop inside one call, retrying until success or exhaustion | A crashed process loses an internal loop's progress silently; routing through `RETRY_WAIT` makes every attempt a durable, committed transition — exactly M1's own "resumable, idempotent" property, now exercised for real |
| Worktree reuse across repairs | Reset the same worktree (`git reset --hard` + `clean -fd`) | Create a fresh worktree per attempt | `create_worktree`'s concurrency ceiling would make repeated attempts for the same run look like concurrent runs; resetting is cheaper and the semantics (discard the failed attempt's changes) are exactly what's needed |
| `needs_more_context` handling | Escalate to `BLOCKED`, recording the requested path | Auto-retry with an expanded `WorkPacket` including the requested reference | Both are named acceptable in the Evolution Plan's own wording; auto-retry needs cross-call `WorkPacket` state this milestone's fixtures don't justify building yet |
| Allowed-paths policy | Exactly the `code`/`test` references the ladder resolved | A separately configured allow-list per project | "The model may only touch what it was shown" is simpler, requires no new configuration, and is already the right policy for "small, well-scoped maintenance changes" (this project's stated M4 target) |
| Safety rail for real execution | `ProjectPolicy.local_repo_path`, optional, `None` by default | Rely solely on issue #45 staying open | Layered, not redundant: #45 gates production GitHub authorization; `local_repo_path` gates whether EXECUTING can do anything physical at all, independent of GitHub state |

## Open Questions & Future Decisions

### Deferred
1. **Auto-retry with expanded context on `needs_more_context`** — see above; `request_followup_context` exists and works (M3.6), it's just not wired into an automatic retry path yet.
2. **Repository policy checks beyond `pytest`** — M4.4's own wording says "run relevant tests **and repository policy checks**." Only `pytest` is run this milestone (the one already-approved, generically-applicable command); project-specific policy checks (lint config, CI parity) are deferred until a concrete fixture needs them.
3. **Multiple verification commands** — `WorkPacket.verification_commands` can already carry more than `("pytest",)`; `run_verifying_step` currently only executes the first/only one. Extending it to run all declared commands is mechanical but not built yet.

## References

- `docs/llds/ctrl-worker-adapter.md` (M4.2/M4.3) — `invoke_worker`/`parse_patch_proposal`, this module's direct inputs
- `docs/llds/ctrl-work-packet.md` (M3.5) — `WorkPacket`, persisted here via `save_work_packet`
- `docs/llds/ctrl-worktree.md` (M2.3) — `create_worktree`/`cleanup_worktree`, extended with `reset_worktree`/`worktree_exists`/`worktree_handle_for`
- `docs/llds/ctrl-sandbox.md` (M2.4) — `run_approved_command`, reused for test verification
- `docs/adr/0009-revision-specific-authorization.md` — the "every capability/worker-call boundary" gate re-check this module's callers in `orchestrator.py` must keep honoring
