# Controller: Orchestrator Specs

Specs for `modok_controller.orchestrator`.

LLD: `docs/llds/ctrl-orchestrator.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.

---

- [x] **CTRL-ORCH-001** [U]: `run_cycle` shall call `consume_once` before processing any candidates, and shall carry its `needs_reconciliation` flag into the returned `CycleResult`.
- [x] **CTRL-ORCH-002** [U]: For every row returned by `candidates_for_project`, `run_cycle` shall call `create_run_from_candidate` (idempotent) and then advance that run.
- [x] **CTRL-ORCH-003** [U]: A run already in a terminal state (`COMPLETED`, `REJECTED`, `FAILED`, `CANCELLED`, `BLOCKED`) shall not be advanced further by `run_cycle`.
- [x] **CTRL-ORCH-004** [U]: An authorized, non-blocked run shall reach `COMPLETED` within a single `run_cycle` call, having passed through `EXECUTING`, `VERIFYING`, and `REVIEW_READY` with no capability or worker call performed at any step.
- [x] **CTRL-ORCH-005** [U]: Calling `run_cycle` a second time, with the same candidates and the same `LiveIssueState`, shall not change the outcome of any run already in a terminal state, and shall not duplicate any `run_transitions` row for a transition already recorded. `CycleResult`'s lists report only runs that *changed* state during that specific call — a run already `COMPLETED` before the call started shall not reappear in `completed` on a subsequent call with nothing new to do.
- [x] **CTRL-ORCH-006** [U]: A run interrupted after reaching `AUTHORIZED` but before `EXECUTING` (simulating a crash) shall, on the next `run_cycle` call, resume from `AUTHORIZED` and reach `COMPLETED` — not be skipped, and not be re-authorized from `RECEIVED`.
- [x] **CTRL-ORCH-007** [U]: A rejected run (e.g. unauthorized actor) shall appear in `CycleResult.rejected`, not `completed`, and shall not be advanced further on a subsequent `run_cycle` call.
- [x] **CTRL-ORCH-008** [U]: When `live_state_fetch` raises for a given run, `run_cycle` shall catch it, leave that run's state unchanged, add it to `CycleResult.errored`, and continue processing every other candidate in the same cycle — a live-fetch failure for one run shall never abort the rest of the batch. Resolves `CTRL-GHAPI-008`.
