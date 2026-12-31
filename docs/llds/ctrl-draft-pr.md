# Controller: Draft PR Publication (M4.5)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4.5: "Open a draft PR only after required checks succeed; link to the issue and provenance. Report failures and incomplete work honestly. Human review and merge remain mandatory."*

## Context and Design Philosophy

**`PRODUCTION_EXECUTION_ENABLED` is a hard, code-level gate — not a configuration flag, not an environment variable, a literal `False` constant in `draft_pr.py` that `open_draft_pr` checks before doing anything else, including before the idempotency check.** Every other milestone's "production execution stays disabled pending #45" has so far been true only *procedurally* — nothing ever got built far enough to need a real off-switch. M4.5 is the first code that would actually open a pull request against a real repository if it ran unmodified against one, and opening a PR is the single most consequential, hardest-to-undo action this entire system can take. It gets an explicit switch, not an absence of wiring. `open_draft_pr` **raises** `ProductionExecutionDisabledError` when closed — it never silently no-ops, so a caller can never mistake "the gate was closed" for "there was nothing to do."

**`orchestrator.py` treats a closed gate as "stay at `REVIEW_READY`," not as an error, a block, or a failure.** `REVIEW_READY` is not in `TERMINAL_STATES` — a run simply sits there, re-evaluated every cycle, until the gate opens. The moment issue #45 closes and `PRODUCTION_EXECUTION_ENABLED` flips to `True`, every run already waiting at `REVIEW_READY` proceeds to open its draft PR and reach `COMPLETED` on the very next cycle, with no backlog-processing step needed.

**"Completed" means "turned into a draft PR," not "tests passed."** The Evolution Plan's own gate wording is explicit about this ("...verified, reported, and turned into a draft PR"), so `COMPLETED` is reserved for after `open_draft_pr` actually succeeds (or finds the PR already exists). A run whose tests passed but whose gate is closed stays at `REVIEW_READY` — correctly reported as neither completed, blocked, nor failed by `CycleResult` (it simply appears in none of those lists; its real state is queryable via `get_run`).

**The task-result envelope matches `MODOK-Evolution-Plan.md` §4's own wording exactly**: status, changed paths, commands actually executed, verified outcome, evidence pointers, unresolved concerns, and a proposed next action — "it is not a permit to take that action," per that section's own caveat. `build_task_result` (in `execution.py`, not here — it needs the worktree) builds this fresh from the real worktree's uncommitted diff at `REVIEW_READY` time, rather than carrying state from the `EXECUTING` call that applied the patch, so it stays correct even when `REVIEW_READY` is reached on a different orchestrator call than the one that did the work.

**Exactly-once, by the same pattern `github_reporter.py`'s `publish_milestone` already established** (M1, ADR-0005/0010): a local `publications` table row (reused directly — a different `milestone` value, `"draft_pr"`, not a new table) plus a marker HTML comment embedded in the PR body, checked against GitHub's own current state before ever posting. The same three-outcome discipline applies: `FOUND` (marker already present) → already-published, never reposted; `UNCERTAIN` (the list call itself failed) → blocked, never guesses; `NOT_FOUND` → the only outcome that permits a write.

## Module Layout

```python
# draft_pr.py
PRODUCTION_EXECUTION_ENABLED: bool = False  # hard gate, pending issue #45

class ProductionExecutionDisabledError(Exception): ...

@dataclass(frozen=True)
class TaskResult:
    schema_version: int
    run_id: str
    status: str  # "completed" | "failed" | "blocked"
    changed_paths: tuple[str, ...]
    commands_executed: tuple[str, ...]
    verified: bool
    evidence_pointers: tuple[str, ...]
    unresolved_concerns: tuple[str, ...]
    proposed_next_action: str

class GitHubPrApi(Protocol):
    def list_pull_requests(self, repo, head_branch) -> list[dict]: ...
    def create_pull_request(self, repo, head_branch, base_branch, title, body, *, draft) -> str: ...

def build_pr_marker(run_id: str) -> str: ...
def build_pr_body(task_result: TaskResult, issue_number: str, marker: str) -> str: ...
def open_draft_pr(run_id, repo, issue_number, head_branch, base_branch, task_result, github_api, *, path=None) -> PublishOutcome: ...
```

`HttpGitHubApi` (`github_api.py`, M1) gains `list_pull_requests`/`create_pull_request` — completed for real, unit-tested against mocked HTTP, carrying the exact same honesty caveat the file's own docstring already states for its other two methods: **code-complete, NOT YET VERIFIED AGAINST THE REAL GITHUB API.** That verification is issue #45's job, not this milestone's, regardless of how correct this code is believed to be.

**`orchestrator.py`'s `REVIEW_READY` wiring**:

```python
if state == "REVIEW_READY":
    task_result = build_task_result(run)
    try:
        open_draft_pr(run_id, policy.repo, run["ticket_id"], f"modok-run/{run_id}",
                       policy.allowed_branch, task_result, github_api_fn(), path=path)
    except ProductionExecutionDisabledError:
        return  # stays at REVIEW_READY; next cycle re-checks the gate
    transition(run_id, "COMPLETED", path=path)
    _cleanup_run_worktree(run, policy, path=path)
```

`github_api_fn` is injectable (same DI convention as `modok_call`/`live_state_fetch`/`run_executing_step_fn`), defaulting to `HttpGitHubApi` — safe to construct unconditionally since its `__init__` does no token check; the token is only read inside a method call, which never happens while the gate is closed.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Gate representation | A literal module-level `bool` constant, checked first inside `open_draft_pr` | An environment variable; a `ProjectPolicy` field; relying on no caller ever being wired up | A constant in source is the most auditable form — grep finds it, a diff on it is a deliberate, reviewable change; an env var could be set accidentally on a real machine; a policy field would need per-project discipline instead of one global, obviously-correct default |
| Closed-gate orchestrator behavior | Stay at `REVIEW_READY` (not terminal, not an error) | Transition to a new "pending production" state; treat as `BLOCKED` | `REVIEW_READY` already means "ready for the final step"; inventing a new state for "the final step's switch is off" adds a state M1's `TRANSITIONS` never anticipated for no behavioral benefit; `BLOCKED` would misreport a correctly-functioning, temporarily-gated run as a failure |
| `publications` table reuse | Same table, `milestone="draft_pr"` | A new `pr_publications` table | Identical shape (run_id, milestone, published_at) to what M1 already built for comment publication; a second table for the same concept would be unjustified duplication |
| `HttpGitHubApi` PR methods | Completed now, alongside the gate | Deferred until #45, leaving `GitHubPrApi` real-adapter-less | The adapter and the gate are independent concerns — "is this code correct" vs. "is it allowed to run for real." Building the adapter now, gated shut, means #45's actual job becomes verification only, not also implementation |

## Open Questions & Future Decisions

### Deferred
1. **Marking the PR ready for review / auto-merge** — explicitly out of scope forever at this stage: "human review and merge remain mandatory" is a standing invariant, not a milestone-specific limitation.
2. **PR update on re-verification** — if a `REVIEW_READY` run's worktree somehow changes between cycles (shouldn't happen given the lease/concurrency model, but not structurally impossible), `open_draft_pr`'s idempotency check would correctly skip re-posting; it does not currently *update* an existing PR's body with fresher provenance. Not needed by any fixture yet.

## References

- `docs/llds/ctrl-github-reporter.md` (M1) — `publish_milestone`'s exact pattern, reused here
- `docs/adr/0005-github-reporting-split.md`, `docs/adr/0010-github-publication-reconciliation.md`
- `docs/llds/ctrl-execution.md` (M4.4) — `build_task_result`, this module's input
- Issue #45 — the live-GitHub-integration verification this module's gate is pending on
