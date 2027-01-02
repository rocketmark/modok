# ADR-0016: Cognitive resource governance — configurable budgets, assignment-level accounting, and a consolidated circuit breaker

Status: Accepted
Date: 2027-01-01
Amends: `0006-resource-governance.md` (Decision #2's concurrency claim), `0011-llm-gateway-reuse-and-cross-plane-resource-contention.md` (budget scope), `0014-bifrost-native-gateway-supersedes-litellm.md` (accounting remains Bifrost-owned; this ADR adds reconciliation on top, not a replacement)

## Context

M4C (#57/#58) closed the `needs_more_context` auto-retry gap and introduced the project's first *independent, bounded* counters (`context_retrieval_count` alongside `retry_count`). Reviewing the checkout for the next milestone — cognitive resource governance, ahead of M5's cloud workers and task decomposition — found:

- Five resource bounds (`MAX_REPAIR_ATTEMPTS`, `MAX_CONTEXT_RETRIEVALS`, `MAX_EXECUTION_WALLCLOCK_SECONDS`, `TOKEN_BUDGET`, `WORK_PACKET_MAX_BYTES`) are hardcoded Python module constants (`controller/src/modok_controller/execution.py:51-56`), with no config-file override and no per-project/per-profile differentiation. `docs/llds/ctrl-context-retrieval.md:144` already names this as deferred, not an oversight.
- "Should we keep going" is decided at five separate call sites across `execution.py` and `orchestrator.py`, not one place.
- CTRL-PROP-008 claims one-in-flight-worker-call concurrency is enforced structurally by the lease mechanism (`run_ledger.acquire_lease`/`release_lease`). This review found **zero callers of either function outside their own tests** — the property is currently false, not merely unevidenced. ADR-0006 Decision #2 made the same claim; it was wrong about the implementation, not about the intent.
- The gateway's Bifrost budget check (CTRL-PROP-018) is scoped to a virtual key, not to a `run_id` or assignment. Nothing today sums token/dollar cost cumulatively per run across repair attempts, retrievals, and restarts — that correlation is only possible today by joining Bifrost's `logs.db` against `run_id` out-of-band, not as a live enforcement path.
- A worker-call timeout (`worker_adapter.py` → `modok_cli.call_modok_json` → `gateway.py`'s `httpx` client) kills the local subprocess/connection only; it does not signal the backend (oMLX, or Bifrost's upstream) to stop an in-flight generation. Verified by reading the actual timeout/cancellation code paths, not assumed.
- No config/circuit-breaker/resource-profile concept exists anywhere in the repo today, under any name.

The operator reviewed two HLD-level forks before this ADR was written (recorded below as Decisions 1 and 5).

## Decisions

1. **Budget exhaustion reuses the existing `BLOCKED` state with a dedicated reason (`budget_exhausted`), not a new run-ledger state.** No change to `run_ledger.ALL_STATES`/`TRANSITIONS`. Resumption requires the same kind of fresh authorizing event ADR-0009 already requires for any other `BLOCKED` run — here, an operator's authorized budget extension (Decision 6) — never a reuse of a stale authorization. *Operator-selected; alternative considered below.*

2. **Resource limits move into a Pydantic-validated `[controller.resource_profiles.<profile>]` table in the existing `~/.modok/config.toml`**, not a new config file and not the diagnostic-plane gateway's existing unvalidated-raw-dict pattern (`gateway.py:_load_config`) — that pattern was itself flagged during this review as a footgun (`cloud_admission_ceiling` is read from a raw dict with no schema enforcing it). Three named profiles ship: `routine`, `engineering`, `research` — differing primarily in active-context token budget (modest, 8K-32K, for `routine`/`engineering`; larger only for `research`) and assignment-level cumulative budgets. A run resolves and pins exactly one profile at `AUTHORIZED→EXECUTING`, consistent with the "policy snapshot" the Evolution Plan's §4 cross-cutting contract already requires the run ledger to persist. Unset fields fall back to today's hardcoded values, so default behavior is unchanged.

3. **Assignment-level cumulative usage is tracked in a new, pointer/aggregate-only `usage_events` table in the existing run-ledger SQLite database** (not a new database, not Quine), reconciled against Bifrost's own accounting by the correlation identifiers M4D-R already forwards (`x-bf-session-id`=`run_id`) — never by trusting a worker's self-reported token counts. A `UNIQUE` constraint on Bifrost's own log-row id is the mechanism preventing double-counting across retries, restarts, and repeated reconciliation calls (acceptance criterion: "does not double count on recovery"). Missing or unverifiable usage data is treated as budget-exhausted, never as unlimited authorization — this extends CTRL-PROP-018's existing fail-closed discipline to the new assignment-level check rather than inventing a separate, weaker one.

4. **A new `resource_guard` module consolidates the five existing scattered checks plus the new ones**, consulted at the same call boundaries that already re-check authorization (ADR-0009) — reusing that boundary rather than inventing a new one. The three bounds M4C introduced keep their exact current semantics (no behavior change); new checks are the assignment budget (Decision 3) and a repeated-identical-retrieval-request limit, counted independently of the total retrieval-iteration count (a worker that asks for the same file five times in a row should trip a distinct, tighter breaker than one that asks for five genuinely different files).

5. **Wiring the existing, already-tested `acquire_lease`/`release_lease` functions into `orchestrator.py` is in scope for this milestone**, closing the CTRL-PROP-008 gap found above rather than deferring it to a separate issue. *Operator-selected; alternative considered below.*

6. **Operator control reuses the existing `modok-controller` CLI and the ADR-0009 human-operator allowlist — no new dashboard, no new authorization mechanism.** A budget extension or resume is itself an authorizing event: it must come from a human operator on the allowlist, never a bot/service identity (matching ADR-0009's existing "no non-human actor ever qualifies" rule exactly, extended to this new event type), and is recorded with operator identity, justification, and timestamp. The existing GitHub Reporter posts confirmation — no new reporting channel.

7. **Mid-flight cancellation is not claimed beyond what is verified.** Today's timeout mechanism drops the client-side connection only; it does not stop backend computation. This milestone's circuit breakers are a "stop requesting further calls" mechanism, not a "stop an in-flight call" mechanism, unless investigation (tracked as M4G.7) finds a genuine server-side cancel path in Bifrost or oMLX — in which case it is wired as a best-effort addition, still documented precisely rather than assumed reliable.

## Alternatives considered

- **A new `SUSPENDED` state, distinct from `BLOCKED`.** Cleaner conceptual separation (a budget problem isn't an evidence problem), but touches `run_ledger.ALL_STATES`/`TRANSITIONS` and every place that pattern-matches on state, for a distinction the existing `blocked_reason` field (already used for "stale authorization" vs. other `BLOCKED` causes) can express without a state-machine change. Rejected by the operator in favor of Decision 1, on the same "minimize footprint" reasoning ADR-0015 used for M4C's own resumption mechanism. Revisit if a future milestone needs budget-exhausted runs to be independently queryable/schedulable in a way a `blocked_reason` string can't express.
- **Splitting the lease-mechanism fix into a separate bug-fix issue.** Would keep this milestone's diff focused on genuinely new governance work. Rejected by the operator: concurrency constraints are explicitly in this milestone's own scope, the fix is small (wiring two already-tested functions), and leaving CTRL-PROP-008 false in the property register while shipping an adjacent governance milestone that doesn't fix it was judged a worse outcome than a slightly larger diff.
- **Per-assignment Bifrost virtual keys**, so Bifrost's own budget enforcement became run-scoped directly. Rejected: minting and tearing down a virtual key per run adds operational complexity (credential provisioning, cleanup on every run) disproportionate to the gain, when reconciling the existing single virtual key's logs by correlation ID already gives run-level attribution without new Bifrost-side provisioning.

## Consequences

- No run-ledger state-machine change; existing `BLOCKED`/`RETRY_WAIT` resumability tests continue to cover the mechanics this milestone reuses.
- `controller/` gains its first config module; the five existing hardcoded constants become profile-resolved defaults, not a behavior change by default.
- The lease-mechanism fix is a genuine correctness fix shipped inside a governance milestone, not a new mechanism — CTRL-PROP-008 becomes actually true, not just claimed.
- Accounting remains Bifrost-owned at the mechanism level (ADR-0014 unchanged); this ADR adds a reconciliation layer in the controller's own ledger on top, never duplicating or second-guessing Bifrost's own spend figures, only attributing them per-run and enforcing assignment-level ceilings the gateway itself has no concept of.
- `parent_run_id` (M4G.8) is an unused extensibility stub until M5 — adding it now avoids a later migration once delegated subtasks exist, per the milestone's own "future extensibility" requirement, without building any of M5's actual delegation logic.
