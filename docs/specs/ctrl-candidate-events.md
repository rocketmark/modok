# Controller: Candidate-Event Consumer Specs

Specs for `modok_controller.candidate_events`.

LLD: `docs/llds/ctrl-candidate-events.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.
- **[P]** — Property test (`hypothesis`). Implies [U].

---

## Admission

- [x] **CTRL-EVT-001** [U]: `consume_once` shall insert a `candidate_events` row only for journal entries with `kind == "customer_issue"` whose `data.labels` contains the policy's `trigger_label`; entries of any other kind, or lacking the trigger label, shall not be admitted.
- [x] **CTRL-EVT-002** [U]: The admission key for an admitted entry shall be `f"{policy.repo}:{ticket_id}:{content_hash}"`, where `content_hash` is a deterministic SHA-256 of `(summary, raw_text, sorted(labels), status)`.
- [x] **CTRL-EVT-003** [P]: Inserting the same admission key twice (e.g. processing overlapping or repeated journal ranges) shall never produce more than one `candidate_events` row for that key (`INSERT OR IGNORE` on a `PRIMARY KEY`/`UNIQUE` column) — property-tested across arbitrary repeated/overlapping entry sequences (CTRL-PROP-002).
- [x] **CTRL-EVT-004** [U]: Two distinct revisions of the same issue (same `ticket_id`, different `summary`/`raw_text`/`labels`/`status`) shall produce two distinct admission keys and therefore two distinct `candidate_events` rows.
- [x] **CTRL-EVT-009** [U]: An admitted `candidate_events` row shall carry the journal entry's `author_login` (may be `None`), for M1.3/M1.4's run creation (`issue_author`).
- [x] **CTRL-EVT-010** [U]: `candidates_for_project(project_slug)` shall return every `candidate_events` row for that project, ordered by `journal_seq` ascending.

---

## Cursor

- [x] **CTRL-EVT-005** [U]: `get_cursor(project_slug)` shall return `0` for a project that has never been consumed.
- [x] **CTRL-EVT-006** [U]: After a successful `consume_once` call (no `gap_detected`/`invalid_cursor`), the project's persisted cursor shall equal the response's `next_cursor`, regardless of how many entries in that batch were admitted as candidates.
- [x] **CTRL-EVT-007** [U]: When the journal response has `gap_detected: true` or `invalid_cursor: true`, `consume_once` shall not advance the persisted cursor and shall return `needs_reconciliation=True`.

---

## Reconciliation (deferred scope)

- [D] **CTRL-EVT-008**: A reconciliation sweep that independently rediscovers candidate issues when `gap_detected`/`invalid_cursor` occurs. Deferred — see `docs/llds/ctrl-candidate-events.md` "Scope decisions": no reachable trigger condition exists yet to build or test this against meaningfully.
