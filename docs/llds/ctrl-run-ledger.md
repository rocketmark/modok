# Controller: Run Ledger & Authorization Gate

*Execution Controller plane. M1.3 from `MODOK-Evolution-Plan.md` — the largest and most safety-critical piece of M1. See `docs/adr/0003-sqlite-run-state.md`, `docs/adr/0009-revision-specific-authorization.md`, `docs/adr/0007-pointer-first-execution-plane.md`.*

## Context and Design Philosophy

Owns the state machine every candidate event must pass through before any execution happens, and the two-point (plus every-call-boundary) authorization check that decides whether it's allowed to. Detection (M1.2b) already decided "worth evaluating" — this is where "approved to run" gets decided, and re-decided, against live state rather than trusted once and assumed forever.

**Scope boundary, stated up front:** "live GitHub state" (current label presence, current content hash, current actor) requires an actual GitHub API call with real credentials. The controller's own GitHub bot identity/token is an explicitly open item from the M0 review ("an account action outside this review's authority") — not resolved by this milestone. **This LLD therefore defines the authorization *decision logic* as a pure function of an already-fetched `LiveIssueState`, injected by the caller** — exactly the same shape `modok_cli.call_modok_json` gave M1.2b for the journal boundary. The decision logic (what CTRL-PROP-004/005/006/010 actually require) is fully built and tested now. The concrete "fetch `LiveIssueState` from the real GitHub API" implementation is explicitly deferred until the credential question is resolved — building it against no real token would mean either hardcoding a fake success path or leaving an untestable stub either way, so the honest scoping is: decision logic now, live fetch later, with the seam between them explicit and tested on its own terms.

## Storage

Same SQLite file as `candidate_events` (M1.2b): `~/.modok/controller/run_state.db` (ADR-0003, ADR-0004).

```sql
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    admission_key TEXT NOT NULL UNIQUE,      -- CTRL-PROP-003: at most one run per key
    project_slug TEXT NOT NULL,
    repo TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    state TEXT NOT NULL,
    pinned_content_hash TEXT NOT NULL,       -- the revision this run is authorized against
    issue_author TEXT,                       -- pointer: a GitHub login, never duplicated content
    authorizing_actor TEXT,                  -- distinct from issue_author, never conflated
    authorization_evidence TEXT,             -- JSON pointer: {actor, checked_at, content_hash}
    lease_owner TEXT,
    lease_expires_at TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    blocked_reason TEXT                      -- set only in BLOCKED/REJECTED states
);
CREATE TABLE run_transitions (                -- audit trail, CTRL-PROP-004's evidence
    run_id TEXT NOT NULL,
    from_state TEXT NOT NULL,
    to_state TEXT NOT NULL,
    reason TEXT,
    at TEXT NOT NULL
);
```

Every field here is a pointer or a status enum, never content (ADR-0007) — `authorization_evidence` records *who* and *when*, not the issue body.

## State Machine

Full state set declared now (matching `MODOK-Evolution-Plan.md` §4's documented contract), but M1's own gate only exercises a subset — `PLANNING`/`READY` (M5 decomposition) and `ESCALATED` (M5 cloud-worker escalation) are declared for forward compatibility, not tested here, since nothing in M1 produces them yet:

```
RECEIVED -> AUTHORIZED | REJECTED
AUTHORIZED -> EXECUTING | BLOCKED | CANCELLED
EXECUTING -> VERIFYING | FAILED | RETRY_WAIT | BLOCKED
RETRY_WAIT -> EXECUTING
VERIFYING -> REVIEW_READY | FAILED | RETRY_WAIT | BLOCKED
REVIEW_READY -> COMPLETED
```

`transition(run_id, to_state, reason=None)` validates the requested edge against this table before applying it and raises `InvalidTransitionError` otherwise — CTRL-PROP-004 is enforced mechanically here, not left to call-site discipline. Every transition is appended to `run_transitions`, never overwritten.

**Correction (M4F, found during that milestone's own tests-first work, not introduced by it):** `VERIFYING -> RETRY_WAIT | BLOCKED` were missing from both this table and the code's own `TRANSITIONS` dict, despite `orchestrator.py`'s VERIFYING branch having always called exactly these transitions on a failed verification (`transition(run_id, "RETRY_WAIT", ...)`, `block_run(...)`). No milestone's test suite drove a real verification failure through the actual orchestrator+`transition()` integration path before M4F's own contradiction-triggered re-orientation work needed to (`test_orchestrator.py` had no `"VERIFYING"` reference at all beforehand) — every real verification failure would have raised `InvalidTransitionError`. Fixed in both places; not a new milestone decision, a correction of a stale, never-exercised claim.

## Authorization Gate

```python
@dataclass(frozen=True)
class LiveIssueState:
    actor_login: str
    actor_type: ActorType
    content_hash: str
    label_present: bool

def authorize(run_id, policy: ProjectPolicy, live: LiveIssueState) -> AuthOutcome: ...
    # RECEIVED -> AUTHORIZED, or -> REJECTED
def check_before_execution(run_id, live: LiveIssueState) -> ExecGateOutcome: ...
    # AUTHORIZED -> EXECUTING, or -> BLOCKED / CANCELLED
```

**`authorize` (first gate, `RECEIVED → AUTHORIZED`):**
1. `live.label_present` false → `REJECTED` (reason: `"label not present"`). Not `BLOCKED` — this run was never authorized in the first place, there is nothing to revoke.
2. `live.content_hash != run.pinned_content_hash` → `REJECTED` (reason: `"stale: content changed since detection"`). The candidate that was detected no longer exists in that form; a fresh candidate for the new content (if it still carries the label) will flow through M1.2b independently.
3. `is_authorized_actor(live.actor_login, live.actor_type, policy)` false → `REJECTED` (reason: `"actor not authorized"`).
4. Otherwise → `AUTHORIZED`, recording `issue_author` (from the candidate's original ticket data — a separate field from `authorizing_actor`, never conflated even when the same person), `authorizing_actor = live.actor_login`, `authorization_evidence = {actor, checked_at, content_hash}`.

**`check_before_execution` (second gate, checked again at `AUTHORIZED → EXECUTING` and — per ADR-0009 — at every subsequent capability/worker-call boundary during `EXECUTING`/`VERIFYING`, by calling this same function again before each call):**
1. `live.label_present` false → revocation. If nothing has executed yet (run is still at `AUTHORIZED`) → `CANCELLED`. If already past that (mid-`EXECUTING`/`VERIFYING`) → `BLOCKED` (reason: `"revoked"`) — block at the next safe boundary, preserve whatever exists, no new work dispatched.
2. `live.content_hash != run.pinned_content_hash` → `BLOCKED` (reason: `"stale: content changed after authorization"`), same treatment regardless of phase — a material change after authorization invalidates it outright (CTRL-PROP-010), never executes against either the stale or the new content.
3. Otherwise → proceed (`EXECUTING`, or simply "no blocking condition found" if already executing and this is a re-check before the next call).

Resuming a `BLOCKED`/`REJECTED`/`CANCELLED` run is **not** implemented here — per ADR-0009, resuming requires a genuinely fresh authorizing event, which in this architecture's terms is a fresh `candidate_events` row (new content hash, new detection) flowing through the normal pipeline as a new run, never a mutation of the old one back to a live state. **Superseded M4G, for exactly one cause:** an operator-authorized budget extension has no GitHub event and no new `candidate_events` row to originate a new run from, so `TRANSITIONS` gains one new, narrowly-gated edge (`BLOCKED → EXECUTING`, reachable only via `resource_guard`'s `resume_from_budget_extension`, requiring `blocked_reason == "budget_exhausted"` plus an authorized `budget_extensions` record) — see `docs/llds/ctrl-resource-guard.md` and ADR-0016's correction to its own Decision 1. Revocation and staleness `BLOCKED` runs have no path to that function and remain exactly as unresumable as this paragraph originally stated.

## Scope decisions

**Live GitHub state fetching is not implemented.** `LiveIssueState` is constructed by the caller and injected into `authorize`/`check_before_execution` — exactly the seam `modok_cli.call_modok_json` established for M1.2b. The real implementation (an actual GitHub API call, with the controller's own bot token) is blocked on provisioning that token (M0 review's own flagged open item) and is out of scope here. What's fully built and tested is everything the decision *itself* requires — the part that doesn't change once the fetch exists.

**Leases are a simple owner+expiry pair**, not yet wired to any real concurrency enforcement (that's M4/ADR-0006's "one worker in flight" concern, which has no worker to serialize against yet). `acquire_lease`/`release_lease` exist and are tested for the basic correctness property (can't acquire an unexpired lease someone else holds) without building towards a use case M1 doesn't have yet. **Superseded M4G:** `orchestrator._advance_run` now actually calls `acquire_lease`/`release_lease` around every `EXECUTING`-phase dispatch — see `docs/llds/ctrl-resource-guard.md`. This paragraph is left as the historical record of M1's own scope decision (correctly deferred then, not a bug until M4's worker adapter existed to need it).

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Live-state fetch as an injected value | Pure decision functions taking `LiveIssueState` | Build a real GitHub API client now, using a placeholder token | A placeholder/fake token produces code that looks tested but has never actually been exercised against reality — worse than an honestly-deferred integration point. |
| `REJECTED` vs `BLOCKED` for "never actually authorized" | `REJECTED` for anything caught at the first gate, `BLOCKED`/`CANCELLED` only for revocation/staleness found after `AUTHORIZED` | One combined terminal state | A human reading run history should be able to tell "this was never a legitimate request" from "this was legitimate and something changed" — collapsing them loses that distinction for no benefit. |
| Full state set declared vs. minimal | Full set from the Evolution Plan, most states untested in M1 | Only the states M1 actually reaches | `transition`'s edge table needs to be the *real*, final shape from the start — adding states later would mean re-validating every existing transition against a table that silently grew, a worse order of operations than declaring the shape once and filling in tests milestone by milestone. |

## References

- `docs/adr/0003-sqlite-run-state.md`, `docs/adr/0009-revision-specific-authorization.md`, `docs/adr/0007-pointer-first-execution-plane.md`
- `docs/controller-property-register.md` — CTRL-PROP-003, 004, 005, 006, 010
- `docs/llds/ctrl-policy-config.md` — `is_authorized_actor`, `ProjectPolicy`
- `docs/llds/ctrl-candidate-events.md` — where a run's `admission_key`/`pinned_content_hash` originate
