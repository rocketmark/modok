# Controller: Context Compiler Specs

Specs for `modok_controller.context_compiler`.

LLD: `docs/llds/ctrl-context-compiler.md`

---

## Test Level Convention

- **[U]** — Unit test, with capability functions injected as fakes (same style as `ctrl-orchestrator.md`'s `modok_call`/`live_state_fetch` injection).

---

## The ladder

- [x] **CTRL-CTX-001** [U]: `compile_context` shall call `quine_retrieve_fn(project_slug, ticket_id)` first (rung 1 — known anchors) and use its `affected_areas` to drive rung 2.
- [x] **CTRL-CTX-002** [U]: For each feature named in rung 1's `affected_areas`, `compile_context` shall call `lid_recall_fn(project_slug, feature_slug=...)` (rung 2 — LID registry) to resolve the feature's `DocSection`/`File`/`TestFile` nodes.
- [x] **CTRL-CTX-003** [U]: `compile_context` shall not issue a separate graph-traversal call for "graph neighbors" (rung 3) — the data is already present in rung 1's and rung 2's results.
- [x] **CTRL-CTX-004** [U]: `compile_context` shall call `text_search_fn` (rung 4 — bounded text search) only as a fallback, and only when invoked via `request_followup_context` or an explicit unresolved reference, never unconditionally on every call.
- [x] **CTRL-CTX-005** [U]: `compile_context` shall set `CompiledContext.model_interpretation_used` to `False` unconditionally — rung 5 (targeted model interpretation) is not built in this milestone.

## Content resolution and staleness

- [x] **CTRL-CTX-006** [U]: For each `DocSection`/`File` reference resolved from rungs 1–2, `compile_context` shall call `read_file_fn(repo_path, path)` and slice to the recorded `line_start`/`line_end` rather than trusting any text cached in the graph.
- [x] **CTRL-CTX-007** [U]: When `read_file_fn` returns `status="error"` (file not found) for a reference's path, `compile_context` shall record that `ContextReference` with `status="stale"` and a `reason`, not omit it silently and not raise.
- [x] **CTRL-CTX-008** [U]: When a reference's recorded `line_start`/`line_end` no longer falls within the file's current line count, `compile_context` shall mark that reference `status="stale"` with a `reason` explaining the mismatch, rather than returning truncated or shifted content silently.
- [x] **CTRL-CTX-009** [U]: When a reference resolves and its line range is valid, `compile_context` shall mark it `status="resolved"` and populate `excerpt` with exactly the sliced lines.

## Top-level failure vs. per-reference staleness

- [x] **CTRL-CTX-010** [U]: `compile_context` shall raise `ContextCompilationError` only when the top-level anchor lookup itself fails (`quine_retrieve_fn` returns `status="error"`, e.g. the ticket doesn't exist) — never for an individual stale or unresolved reference, which is recorded in the result instead.
- [x] **CTRL-CTX-011** [U]: When `lid_recall_fn` returns `status="error"` for one affected feature, `compile_context` shall continue compiling the remaining features and record the failure as an `unresolved` reference for that feature, rather than aborting the whole call.

## Pinned revision

- [x] **CTRL-CTX-012** [U]: `compile_context` shall record the repository's current `HEAD` sha as `CompiledContext.pinned_commit`, captured once at the start of the call, so every reference in one `CompiledContext` is resolved against the same revision even if the working tree changes mid-call.

## MAPS/LAPS references

- [x] **CTRL-CTX-013** [U]: `compile_context` shall attempt to locate MAPS/LAPS artifacts (property-register/proof-shaped filenames) near the affected features' own paths via `text_search_fn`, and treat finding none as a normal outcome (empty result), not an error or a stale/unresolved reference.

## Scoped follow-up

- [x] **CTRL-CTX-014** [U]: `request_followup_context(compiled, path, repo_path)` shall resolve exactly the one given `path` (via `read_file_fn`, with the same stale/unresolved marking as `compile_context`) and shall not re-run the ladder or return any reference other than the one requested.

## Issue summary (M4.2)

- [x] **CTRL-CTX-015** [U]: `compile_context` shall set `CompiledContext.issue_summary` from rung 1's `issue.summary` field when present, and to `""` when absent -- surfaced for the worker-adapter prompt (M4.2) to use as its task objective, without a separate call re-fetching text `quine_retrieve_fn` already returned.
