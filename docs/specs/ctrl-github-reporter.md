# Controller: GitHub Reporter Specs

Specs for `modok_controller.github_reporter`.

LLD: `docs/llds/ctrl-github-reporter.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.

---

- [x] **CTRL-GH-001** [U]: `build_marker(run_id, milestone)` shall produce a deterministic string containing both `run_id` and `milestone`, such that two calls with the same arguments produce identical output and two calls with different `milestone` for the same `run_id` produce different output.
- [x] **CTRL-GH-002** [U]: `check_existing` shall return `FOUND` only when at least one comment body contains the exact marker string produced by `build_marker`.
- [x] **CTRL-GH-003** [U]: `check_existing` shall return `NOT_FOUND` when `list_comments` succeeds and no comment body contains any trace of this run's marker.
- [x] **CTRL-GH-004** [U]: `check_existing` shall return `UNCERTAIN`, never `FOUND` or `NOT_FOUND`, when `list_comments` raises.
- [x] **CTRL-GH-005** [U]: `check_existing` shall return `UNCERTAIN` when a comment contains this run's `run=<id>` marker fragment without the full exact marker (an ambiguous or malformed match) — never treated as `FOUND`.
- [x] **CTRL-GH-006** [U]: `publish_milestone` shall not call `post_comment` when `check_existing` (or the local fast-path cache) reports the milestone already published.
- [x] **CTRL-GH-007** [U]: `publish_milestone` shall call `post_comment` with a body containing the exact marker only when `check_existing` returns `NOT_FOUND`.
- [x] **CTRL-GH-008** [U]: `publish_milestone` shall not call `post_comment` when `check_existing` returns `UNCERTAIN`, and shall return an outcome distinct from both `already_published` and `posted`.
- [x] **CTRL-GH-009** [U]: After a successful `post_comment` or a `FOUND` result, `is_already_published(run_id, milestone)` shall return `True` for subsequent calls without requiring another `list_comments` call.
