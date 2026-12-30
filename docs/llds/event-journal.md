# Event Journal

*Diagnostic Memory plane. M1.2a from `MODOK-Evolution-Plan.md`. The one piece of new diagnostic-plane code the Execution Controller plane's architecture requires — see `docs/adr/0008-durable-event-journal.md`.*

## Context and Design Philosophy

The Candidate-Event Consumer (controller, M1.2b) needs a durable record of GitHub events that might warrant authorized execution work. An in-memory subscription to the existing poll pipeline's already-normalized `IngestEvent` stream (`run_ingest_event`, `docs/llds/continuous-ci-ingestion.md` § Prerequisite) is not durable — if the controller is down, or crashes mid-consumption, the event is gone the moment the poll cycle's resource-type cursor advances. This journal exists to remove that gap.

**Scope, deliberately minimal:** only `kind == "customer_issue"` events are journaled. Those are the only `IngestEvent` kind that could ever carry the controller's triggering label — `Fix`/`Investigation`/`Milestone`/`FileEscalation`/`RootCauseEscalation` events are diagnostic-plane facts with no bearing on execution authorization, and journaling them would make this a generic graph-write log rather than the narrowly-scoped "candidate-triggering event" record `docs/adr/0008` actually calls for.

**Ordering guarantee, achieved structurally, not by a new cross-store transaction.** `run_ingest_event` is called once per event, inside the per-project batch loop (`GitHubPollAdapter._poll_once` → `ingester.run()`), strictly before that batch's `save_last_github_sync` call. Appending the journal row inside `run_ingest_event`'s `customer_issue` branch — before the Quine write, so a journal failure never leaves a half-written Quine node behind either — means every journal row for a batch is durably committed before that batch's cursor can advance, and a journal-write exception propagates up through the existing `except Exception: ... continue` in the poll loop exactly like any other failure, which already skips the cursor save. No change to `github_poll.py`'s structure, cursor-advance logic, or `_update_project_config_field` was needed to get this property — it already held given where `run_ingest_event` sits in the call graph; this LLD just journals inside it.

## Module Layout

```
src/modok/ingestion/event_journal.py
    JOURNAL_PATH = ~/.modok/event_journal.db
    append_journal_entry(event: IngestEvent) -> int        # returns journal_seq
    read_since(project_slug, since_cursor, limit=1000) -> JournalReadResult
    prune_journal(max_rows=5_000_000, max_age_days=90) -> int   # returns rows pruned
```

A new SQLite database, separate from Quine (an event log is operational handoff data, not a validated graph fact) and separate from the controller's own run ledger (`~/.modok/controller/run_state.db`, ADR-0003) — this is diagnostic-plane data, owned and written only here.

### Schema

```sql
CREATE TABLE journal (
    journal_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL,
    kind TEXT NOT NULL,
    data_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_journal_project_seq ON journal(project_slug, journal_seq);
```

`journal_seq` is a single global `AUTOINCREMENT`, not a separate per-project counter. A filtered subsequence of a strictly increasing sequence is still strictly increasing (with gaps) — sufficient for an opaque watermark, and avoids real complexity (per-project counter bookkeeping) for no behavioral benefit `docs/adr/0008`'s ordering guarantee actually needs.

### `read_since` — the three-way signal (ADR-0008)

```python
@dataclass(frozen=True)
class JournalReadResult:
    entries: list[dict]
    next_cursor: int | None
    gap_detected: bool = False
    invalid_cursor: bool = False
    earliest_available_cursor: int | None = None
```

- **Normal**: `since_cursor <= max(journal_seq)` for the project and no rows before it were pruned past the requested position → `entries` (possibly empty, if genuinely caught up), `gap_detected=False`, `invalid_cursor=False`.
- **`gap_detected`**: `since_cursor` is non-zero and below `min(journal_seq) - 1` for the project (rows between them were pruned) → empty `entries`, `earliest_available_cursor` set to the oldest row still retained. `since_cursor == 0` is never a gap — a consumer starting completely fresh has nothing to reconcile against.
- **`invalid_cursor`**: `since_cursor` is negative, or greater than the project's current maximum `journal_seq` (a position that cannot correspond to any real past state — e.g. a cursor restored from a stale backup, or copied from a different project).

## Scope of M1.2a's retention implementation (deliberate simplification)

`docs/adr/0008` specifies a two-tier retention design: a consumer-aware soft floor ("don't prune past what every registered consumer has acknowledged") plus an independent hard storage ceiling. **M1.2a implements the hard ceiling only.** The soft floor requires tracking what cursor position each named consumer has acknowledged — infrastructure that has no reason to exist yet, because the one consumer this journal serves (the controller's M1.2b) does not exist as a running process in this same commit. Building consumer-acknowledgment tracking against zero live consumers would be exactly the kind of premature complexity the M0 review asked to be challenged. The hard ceiling (`prune_journal`, 5,000,000 rows / 90 days, whichever is hit first) is implemented in full, including the visible-warning requirement — `docs/adr/0008` said this should surface through `IngestionReport`, which doesn't apply here (the poll cycle has no `IngestionReport`; it prints directly to stderr, e.g. `"github-poll: sync failed for {slug}: {exc}"`). `prune_journal`'s caller in `github_poll.py` prints a matching stderr line when rows were pruned, which is the real mechanism this project already uses for poll-cycle visibility — corrected here rather than left pointing at a mechanism that was never actually in scope. **Revisit the soft floor once M1.2b's consumer is real and this journal has been observed actually approaching the hard ceiling** — not before.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Journal scope | `customer_issue` events only | Every `IngestEvent` kind | Only `CustomerIssue` can carry the trigger label; journaling everything would make this a generic write log, not the narrow candidate-event record ADR-0008 describes. |
| Ordering mechanism | Journal write inside `run_ingest_event`, relying on existing call-graph ordering | A new shared transaction spanning the SQLite journal and the TOML cursor file | No existing atomic-write primitive exists for the TOML cursor (confirmed: `_update_project_config_field` is a plain read-modify-write with no locking). Building one would be substantial new infrastructure for a guarantee the existing call ordering already provides for free. |
| Retention (M1.2a) | Hard ceiling only | Full consumer-aware soft floor now | No live consumer exists yet to track acknowledgment against; see the dedicated section above. |
| Visible-warning mechanism | stderr print, matching existing poll-cycle convention | `IngestionReport.warnings` | `IngestionReport` is `modok ingest`'s report type; the GitHub poll cycle doesn't use it at all today — `docs/adr/0008`'s text pointed at a mechanism that doesn't apply to this call site. |

## References

- `docs/adr/0008-durable-event-journal.md`
- `docs/controller-high-level-design.md` § System Design
- `src/modok/webhook/pipeline.py` — `run_ingest_event`, the interception point
- `src/modok/webhook/adapters/github_poll.py` — the poll cycle whose existing ordering this relies on
