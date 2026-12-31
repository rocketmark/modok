# Controller: Candidate-Event Consumer

*Execution Controller plane. M1.2b from `MODOK-Evolution-Plan.md`. See `docs/adr/0004-event-handoff-and-authorization.md`, `docs/adr/0008-durable-event-journal.md`.*

## Context and Design Philosophy

Consumes the diagnostic plane's event journal (M1.2a) through the CLI/JSON boundary (`modok_cli.call_modok_json`, never a direct import), maintains its own persistent cursor per project (efficiency only — correctness comes from the `UNIQUE` constraint on `admission_key`, same as the journal's own replay-safety argument), and mechanically checks for the configured trigger label before admitting a candidate. **Detection is not authorization** (ADR-0004): admitting a row here means "worth evaluating," never "approved to run" — the full authorization check (actor type, revocation, revision-pinning) is M1.3's job, checked fresh against live GitHub state regardless of what this stage decided.

**Storage.** `candidate_events` lives in the *same* SQLite file as the run ledger (`~/.modok/controller/run_state.db`, ADR-0003) — not a separate file — per ADR-0004's explicit statement. M1.3 (not yet built) adds the `runs` table to this same file; M1.2b only creates `candidate_events` and its own `journal_cursors` table.

**Admission key.** `f"{repo}:{ticket_id}:{content_hash}"`. `content_hash` is a deterministic SHA-256 of the journal entry's `(summary, raw_text, sorted(labels), status)` — this is what makes a *distinct revision* of the same issue (an edit, a label change) produce a *distinct* candidate, consistent with ADR-0009's revision-pinned authorization: the same issue carrying the trigger label twice, with different content each time, are two different authorization requests, not duplicates of one.

## Two gaps found and closed while implementing this

1. **Trigger-label check needs label data the journal didn't carry.** Fixed as its own prerequisite commit (`GHING-ISSUE-004`): `CustomerIssueData` now carries raw `labels`, propagated through both the poll and webhook-push ingestion paths.
2. **Policy lookup needs a `project_slug`-keyed config.** Fixed as its own prerequisite commit (`CTRL-POLICY-008`): `PolicyConfig` is keyed by `project_slug`, not `repo` — the journal is keyed by `project_slug`, and there was previously no way to resolve one from the other.

## Module Layout

```
controller/src/modok_controller/candidate_events.py
    RUN_STATE_PATH = ~/.modok/controller/run_state.db
    content_hash(data: dict) -> str
    get_cursor(project_slug) -> int                 # 0 if never consumed
    set_cursor(project_slug, cursor) -> None
    consume_once(project_slug, policy: ProjectPolicy) -> ConsumeResult
```

```python
@dataclass(frozen=True)
class ConsumeResult:
    admitted: int
    needs_reconciliation: bool  # True on gap_detected or invalid_cursor
    cursor_advanced_to: int | None
```

### `consume_once` — control flow

1. Read the project's persisted cursor (0 if never consumed).
2. Call `modok_cli.call_modok_json(["events", "--project", project_slug, "--since-cursor", str(cursor)])`.
3. If the response's `gap_detected` or `invalid_cursor` is true: return `ConsumeResult(admitted=0, needs_reconciliation=True, cursor_advanced_to=None)` — **the cursor is not advanced**, since we cannot trust what would be skipped over. See "Deferred: the reconciliation sweep itself" below.
4. Otherwise, for each `entries` row with `kind == "customer_issue"` and the policy's `trigger_label` present in that entry's `data.labels`: compute `content_hash`, build the admission key, `INSERT OR IGNORE` into `candidate_events`.
5. Advance the persisted cursor to the response's `next_cursor` regardless of whether any entry became a candidate — every entry in the batch has been *seen*, whether or not it was admitted.

## Scope decisions (both deliberate, both documented, neither silent)

**The reconciliation sweep itself is deferred, not built in M1.2b.** ADR-0008 describes it as reusing "a new bounded `modok list-ready-issues --project <slug> --json`-style read" — a CLI command that does not exist yet, and cannot usefully be exercised yet either: nothing has run long enough in this project's history to approach the event journal's retention ceiling, so `gap_detected`/`invalid_cursor` cannot currently occur in practice. `consume_once` correctly *detects* both conditions and refuses to silently advance past them (the safety property that matters), but the actual sweep — a second, independent way to rediscover candidate issues — is tracked as a named follow-up rather than spuriously built against a scenario that can't yet be exercised or tested meaningfully.

**No explicit "exclude the controller's own bot identity" check at this stage**, despite ADR-0004 naming it. Investigated directly: the GitHub Reporter (M1.5) only posts comments and opens PRs — neither action is a `kind: customer_issue`-producing webhook action (`_ISSUE_ACTIONS = {"opened", "edited", "labeled", "closed", "reopened"}` in `src/modok/webhook/adapters/github.py`; a comment is a separate, unhandled webhook event type). There is currently no code path in this architecture where the controller's own activity could produce a `customer_issue` journal entry at all, so there is nothing to exclude yet. If that changes (e.g. a future milestone has the controller edit issue state directly), this becomes a real gap requiring actor-identity plumbing on `CustomerIssueData` (the same kind of extension `labels` just was) — not assumed away, just not yet applicable. Separately and more importantly: even if a self-generated candidate event were somehow admitted here, M1.3's authorization gate structurally rejects it — `is_authorized_actor` never returns `True` for a non-human actor (ADR-0009, CTRL-PROP-005) — so this is defense in depth, not the only thing standing between a self-trigger and an authorized run.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| `candidate_events` storage | Same SQLite file as the run ledger | A separate file | ADR-0004 states this explicitly; keeping both in one file also means a single backup/retention policy (ADR-0003) covers both. |
| Cursor advance on a partial batch | Advance to `next_cursor` after processing every entry in the response, labeled or not | Advance only past admitted (candidate) entries | The cursor's job is "what has this consumer *seen*," not "what did it find interesting" — advancing only past interesting entries would mean re-scanning (and re-hashing) every uninteresting entry on every future call, an unbounded and pointless cost as the journal grows. |
| Reconciliation sweep | Deferred (see above) | Build it now against a synthetic gap | Rejected — a sweep built and tested only against an artificially-forced scenario, with no real trigger condition reachable yet, is exactly the premature complexity this review has repeatedly asked to be challenged. |

## References

- `docs/adr/0004-event-handoff-and-authorization.md`, `docs/adr/0008-durable-event-journal.md`, `docs/adr/0003-sqlite-run-state.md`
- `docs/llds/ctrl-modok-cli-boundary.md` — the subprocess call this module makes
- `docs/llds/event-journal.md` — the producer side
- `docs/llds/ctrl-policy-config.md` — `ProjectPolicy.trigger_label`, `.repo`
