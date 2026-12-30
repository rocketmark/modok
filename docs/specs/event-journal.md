# Event Journal Specs

Specs for `modok.ingestion.event_journal` and the `modok events` CLI command.

LLD: `docs/llds/event-journal.md`

---

## Test Level Convention

See `docs/testing-standard.md` for full definitions.

- **[U]** — Unit test with mocked dependencies.
- **[P]** — Property test (`hypothesis`). Implies [U].

---

## Append

- [x] **SI-JOURNAL-001** [U]: The system shall append a journal row (`project_slug`, `kind`, `data_json`, `created_at`) for every `IngestEvent` with `kind == "customer_issue"` routed through `run_ingest_event`, and shall not append a row for any other `kind`.
- [x] **SI-JOURNAL-002** [U]: `append_journal_entry` shall assign each row a `journal_seq` value strictly greater than every `journal_seq` assigned before it, across all projects.
- [x] **SI-JOURNAL-003** [U]: The journal write inside `run_ingest_event`'s `customer_issue` branch shall occur before the Quine `upsert_node` call for that event, so a journal-write failure never leaves a half-written Quine node.
- [x] **SI-JOURNAL-004** [U]: When `append_journal_entry` raises, the exception shall propagate out of `run_ingest_event` uncaught, so the calling poll-cycle batch's resource-type sync cursor does not advance for that batch.

---

## Read

- [x] **SI-JOURNAL-005** [U]: `read_since(project_slug, since_cursor)` shall return all journal rows for `project_slug` with `journal_seq > since_cursor`, ordered ascending, up to `limit` (default 1000).
- [x] **SI-JOURNAL-006** [U]: When `since_cursor` is non-zero and less than `min(journal_seq) - 1` for rows currently retained for `project_slug`, `read_since` shall return `gap_detected=True`, an empty `entries` list, and `earliest_available_cursor` set to the oldest retained `journal_seq`, rather than an empty result indistinguishable from "fully caught up."
- [x] **SI-JOURNAL-007** [U]: `since_cursor == 0` shall never produce `gap_detected=True`, regardless of what the project's earliest retained row is.
- [x] **SI-JOURNAL-008** [U]: When `since_cursor` is negative or greater than the project's current maximum `journal_seq`, `read_since` shall return `invalid_cursor=True` and an empty `entries` list, distinct from `gap_detected`.
- [x] **SI-JOURNAL-009** [P]: For any sequence of appends followed by a read with an arbitrary `since_cursor` in `[0, max_journal_seq]` with nothing pruned, `read_since` shall return exactly the rows with `journal_seq > since_cursor`, no more and no fewer (property-tested — replay safety for the consumer depends on this being exact, per `docs/controller-property-register.md` CTRL-PROP-001/002).

---

## Retention

- [x] **SI-JOURNAL-010** [U]: `prune_journal` shall delete rows older than `max_age_days` (default 90) and, independently, the oldest rows in excess of `max_rows` (default 5,000,000), and shall return the total number of rows deleted.
- [x] **SI-JOURNAL-011** [U]: When `prune_journal` deletes one or more rows, the GitHub poll cycle shall print a warning to stderr naming the number of rows pruned, matching this project's existing poll-cycle warning convention (`github_poll.py`'s direct stderr prints) rather than `IngestionReport`, which the poll cycle does not use.

---

## `modok events` CLI command

- [x] **SI-JOURNAL-012** [U]: `modok events --project <slug> --since-cursor <N>` shall call `read_since(slug, N)` and print the result; with `--json`, the JSON object shall include `schema_version` (per `docs/specs/cli-json-contract.md`), `project`, `entries`, `next_cursor`, `gap_detected`, `invalid_cursor`, and `earliest_available_cursor`.
- [x] **SI-JOURNAL-013** [U]: `modok events` shall not ping Quine and shall not require it to be reachable — it reads only the local event journal.
- [x] **SI-JOURNAL-014** [U]: When `--project <slug>` is not present in `~/.modok/config.toml`, `modok events` shall exit `1` before reading the journal.
