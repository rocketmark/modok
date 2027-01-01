# Controller: Bounded Iterative Context Retrieval Specs

Specs for `modok_controller.context_compiler.resolve_retrieval_request` (M4C) — the dispatcher `run_executing_step` uses to honor a `needs_more_context` request. See `docs/specs/ctrl-execution.md`'s own "Bounded iterative context retrieval (M4C)" section for how `run_executing_step` integrates this; see `docs/specs/ctrl-run-ledger.md` CTRL-RUN-020–024 for the durable counters/table this relies on.

LLD: `docs/llds/ctrl-context-retrieval.md`

---

## Test Level Convention

- **[U]** — Unit test, with capability functions (`read_file_fn`/`lid_recall_fn`) injected as fakes.
- **[G]** — Git-backed, against a real throwaway repository (path-containment cases specifically).

---

## Request dispatch

- [x] **CTRL-RETR-001** [U]: `resolve_retrieval_request(requested, ...)` shall dispatch to `lid_recall_fn` with `feature_slug=<slug>` when `requested` is exactly `"feature:<slug>"`, and to `lid_recall_fn` with `module_slug=<slug>` when `requested` is exactly `"module:<slug>"`, with `capability_used` set accordingly in the returned `RetrievalOutcome`.
- [x] **CTRL-RETR-002** [U]: `resolve_retrieval_request` shall dispatch to `read_file_fn` for any `requested` value that does not match the `feature:`/`module:` prefix form, including a bare path, an unrecognized prefix, and an empty string — `capability_used="read_file"` in every such case.
- [x] **CTRL-RETR-003** [U]: `resolve_retrieval_request` shall return `outcome="rejected"` (not calling `lid_recall_fn` at all) when `requested` is `"feature:"` or `"module:"` with an empty slug.

## Authorization and containment (CTRL-PROP-012, CTRL-PROP-019)

- [x] **CTRL-RETR-004** [G]: When the dispatched `read_file_fn` path resolves outside the repository root (a `..` segment or a symlink escape), `resolve_retrieval_request` shall catch the resulting `PathEscapeError` and return `outcome="rejected"` — it shall never propagate as an uncaught exception, and the escaped location's content shall never appear in the returned `RetrievalOutcome`.
- [x] **CTRL-RETR-005** [U]: `resolve_retrieval_request` shall never call any capability other than `read_file_fn`/`lid_recall_fn` (CTRL-PROP-016 — the closed capability registry is not bypassed by this dispatcher minting a new call path).

## Outcome classification

- [x] **CTRL-RETR-006** [U]: `resolve_retrieval_request` shall return `outcome="resolved"` with a populated `ContextReference` (kind `"code"`/`"test"` for `read_file`, `"lld"`/`"hld"`/`"spec"`/`"code"`/`"test"` per node type for `lid_recall` — same kind mapping `compile_context` already uses) when the dispatched capability succeeds.
- [x] **CTRL-RETR-007** [U]: `resolve_retrieval_request` shall return `outcome="unresolved"` (not `"rejected"`) when the dispatched capability returns `status="error"` for a reason other than a path escape (e.g. file not found, `lid_recall` finds no matching feature/module) — `reference` is `None` in this case.
- [x] **CTRL-RETR-008** [U]: `RetrievalOutcome.reference` shall be `None` whenever `outcome` is `"rejected"` or `"unresolved"`, and non-`None` whenever `outcome` is `"resolved"`.

- [x] **CTRL-RETR-011** [U]: When `lid_recall_fn`'s response contains more than one candidate node for a `feature:`/`module:` request, `resolve_retrieval_request` shall prefer a `DocSection` node over a `File`/`TestFile` node, and shall try the next candidate (in that same priority order) rather than returning `"unresolved"` when the first candidate's own file no longer resolves (stale). Exactly one reference is returned per request — this milestone does not bundle every node a feature/module touches into a single retrieval.

## Determinism and no side effects

- [x] **CTRL-RETR-009** [U]: `resolve_retrieval_request` shall perform no write of any kind — every dispatched capability is read-only (`SideEffect.NONE`), and this function itself persists nothing; persistence is the caller's (`run_executing_step`/`record_context_retrieval`) responsibility.
- [x] **CTRL-RETR-010** [U]: Calling `resolve_retrieval_request` twice with the same `requested` value against an unchanged repository state shall return equal `RetrievalOutcome`s (idempotent, consistent with every other capability in this registry).
