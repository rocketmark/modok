# Controller: Read-Only Capabilities Specs

Specs for `modok_controller.capabilities.read_only`.

LLD: `docs/llds/ctrl-readonly-capabilities.md`

---

## Test Level Convention

- **[U]** — Unit test. Git-backed capabilities are tested against real throwaway repositories, not mocked.

---

## Repository identity

- [x] **CTRL-RO-001** [U]: `repo_identity(repo_path)` shall return `data` containing the current `sha` (`git rev-parse HEAD`), `branch` (`git rev-parse --abbrev-ref HEAD`), and `remote_url` (`git remote get-url origin`, or `None` if no `origin` remote is configured).

## Git diff/history

- [x] **CTRL-RO-002** [U]: `git_diff(repo_path, base_sha, head_sha)` shall return the diff text between the two revisions in `stdout_excerpt`, truncated per `ResourceLimits.max_output_bytes`.
- [x] **CTRL-RO-003** [U]: `git_log(repo_path, since_sha=None, max_commits=100)` shall return `data["commits"]` as a list of `{sha, author, summary}` dicts, newest first, capped at `max_commits`.
- [x] **CTRL-RO-004** [U]: When `since_sha` is given, `git_log` shall return only commits after it (`since_sha..HEAD`), not the full history.

## File/anchor lookup

- [x] **CTRL-RO-005** [U]: `read_file(repo_path, relative_path, max_bytes=100_000)` shall return the file's content in `stdout_excerpt`, truncated at `max_bytes`.
- [x] **CTRL-RO-006** [U]: `read_file` shall raise `PathEscapeError` (propagated, not swallowed) when `relative_path` resolves outside `repo_path`.
- [x] **CTRL-RO-007** [U]: `read_file` shall return `status="error"` with a clear `error_message`, not raise, when the file does not exist.

## Bounded text search

- [x] **CTRL-RO-008** [U]: `text_search(repo_path, pattern, max_results=50)` shall never invoke a shell — matches are found via Python `re` against file contents read directly, never a subprocess command built from `pattern`.
- [x] **CTRL-RO-009** [U]: `text_search` shall stop collecting matches once `max_results` is reached, regardless of how many files remain unsearched.
- [x] **CTRL-RO-010** [U]: `text_search` shall skip the `.git/` directory and its contents.

## LID arrow resolution / Quine retrieval (CLI/JSON reuse)

- [x] **CTRL-RO-011** [U]: `lid_recall(project_slug, feature_slug=...)` shall call `modok_cli.call_modok_json(["recall", "--project", project_slug, "--feature", feature_slug])` and return its payload as `CapabilityResult.data` unmodified.
- [x] **CTRL-RO-012** [U]: `quine_retrieve(project_slug, ticket_id)` shall call `modok_cli.call_modok_json(["retrieve", "--project", project_slug, "--ticket", ticket_id])` and return its payload as `CapabilityResult.data` unmodified.
- [x] **CTRL-RO-013** [U]: When the underlying `modok_cli` call raises `ModokCliError`, both `lid_recall` and `quine_retrieve` shall return `status="error"` with the error's message, not propagate the exception.

## Registration

- [x] **CTRL-RO-014** [U]: `register_into(registry)` shall register all seven capabilities, each with `side_effect=SideEffect.NONE` and `idempotent=True`.
