# High-Level Design: MODOK Controller

## Relationship to MODOK

This is the Execution Controller plane, introduced at the M0 architectural review (2026-12-30) alongside `docs/high-level-design.md` (the Diagnostic Memory plane, unchanged). The two are deliberately separate HLDs in one repository — see `docs/adr/0001-controller-plane-separation.md` for why, and `docs/adr/` generally for every cross-cutting decision referenced below.

The controller is, from MODOK's own point of view, nothing more than another caller — the same kind of caller MODOK's existing HLD already names under Target Users ("software agents... MODOK is a tool they call before debugging"). It reaches MODOK exclusively through the CLI's `--json` output (`docs/adr/0002-cli-json-service-boundary.md`). It never imports `modok.*`, never writes to Quine, and never reads Quine directly.

## Problem

A human can authorize a small, well-scoped engineering change on an enrolled repository by labeling a GitHub issue. Today nothing safely turns that authorization into isolated, verified, reviewable work: there is no durable record of what was authorized and what happened, no protection against a crash or a duplicate webhook delivery producing two conflicting attempts, and no separation between "MODOK noticed this issue" (which already happens) and "a human approved spending compute and opening a PR for it" (which doesn't exist yet).

## Approach

Deterministic controller, probabilistic workers. The controller owns every decision about *whether* and *how* something executes; models (local via oMLX, or cloud workers added later) only ever propose plans and patches, which the controller validates before anything is applied to a real worktree. This mirrors `MODOK-Evolution-Plan.md` §1's design invariants directly.

Six disciplines, each resolved by an ADR so this HLD states the decision once rather than re-arguing it:

- **Durable run state** — SQLite, not Quine, not Beads yet (`docs/adr/0003-sqlite-run-state.md`).
- **Event handoff from the diagnostic plane** — a durable, diagnostic-plane-owned event journal, consumed through a persistent cursor into an idempotent candidate-event table; detection and authorization are separate steps (`docs/adr/0004`, `0008`, `0009`).
- **GitHub reporting** — the controller is the sole writer of execution-run comments, under stable external identifiers reconciled before every retry; the diagnostic plane's existing comments are untouched (`docs/adr/0005`, `0010`).
- **Resource sharing** — Quine and the oMLX server are external, never-restarted dependencies; the controller caps itself at one worker in flight through M7, and the diagnostic plane's own independent oMLX usage is a measured, not assumed-away, contention risk (`docs/adr/0006`, `0011`).
- **LLM gateway reuse without breaking plane separation** — the controller reuses the diagnostic plane's actual gateway implementation through a new CLI/JSON command, never through a direct import (`docs/adr/0011`).

Everything *durable* the controller stores is a pointer back to Git, GitHub, or an already-validated MODOK fact — never a transcript or a duplicate of repository content. Transient work packets are a different, bounded-content object with their own lifecycle (`docs/adr/0007-pointer-first-execution-plane.md`).

Critical invariants for all of the above are identified in `docs/controller-property-register.md` (MAPS property-discovery pass, M0-scoped).

## Target Users

**Primary: the repository owner authorizing work.** A human who labels an issue, watches it progress through acknowledgement/status/blocker/completion comments, and reviews the resulting draft PR. The controller does not act without this human's explicit authorization signal (label + policy match) on each run.

**Secondary: deterministic tools and model workers**, called *by* the controller under its authority — not users of the controller themselves. oMLX-hosted local models (reusing MODOK's existing LLM gateway, per the earlier agreement to extend rather than replace it) for the first worker class; cloud workers (Claude Code, Codex) are an explicitly later milestone (M5), gated on verifying their non-interactive invocation and licensing actually permit this use.

**Not a user: MODOK's diagnostic plane.** It is a dependency the controller reads through the CLI boundary, not a peer that initiates or receives anything from the controller.

## Goals

- A human-authorized, small-scoped GitHub issue is carried through evidence-gathering, execution in an isolated worktree, verification, and a draft PR — without manual prompt assembly — for the first supported issue class (M4's target; this HLD describes the architecture that target is built on, not M4 itself).
- Every run is resumable or safely reconcilable after a controller crash or restart, with no duplicate side effects (no duplicate PR, no duplicate comment, no duplicate commit) — falsifiable by a controlled crash-and-restart test.
- Repeated or out-of-order event delivery produces at most one run per admission key — falsifiable by a controlled duplicate-delivery test.
- The diagnostic plane's tests, data, and comment behavior are unaffected by the controller's existence, failure, or absence — falsifiable by disabling the controller entirely and re-running the diagnostic plane's existing test suite and a live standing-query scenario unchanged.
- No unauthorized repository, path, command, credential, merge, or deployment occurs in adversarial/fixture testing of the authorization boundary.

## Non-Goals

- **Not a distributed, multi-writer task system.** Single controller process, sequential execution through M5; parallelism (still single-controller, isolated worktrees) is an explicit, separately-gated M7 concern, not assumed here. (`docs/adr/0003-sqlite-run-state.md`)
- **Not a general-purpose MCP server, yet.** The CLI/JSON boundary is the only integration surface this HLD specifies. MCP's existing, fully-speced, unimplemented design (`docs/llds/mcp-server.md`) is not built as part of this plane unless a concrete non-Python caller justifies it later. (`docs/adr/0002-cli-json-service-boundary.md`)
- **Not a second diagnostic memory.** The controller does not re-derive, cache, or duplicate anything MODOK's graph already knows; it asks MODOK through the CLI boundary each time it needs evidence.
- **Not an autonomous merge or deploy system.** Human review and merge remain mandatory at every milestone through at least M7; this HLD does not describe or enable removing that gate.
- **Does not change MODOK's own Non-Goals.** The diagnostic plane's prohibition on being "a generalized workflow engine" is unchanged *for that plane* — this document is the workflow engine that statement always implicitly excluded, built as its own plane rather than smuggled into the diagnostic plane's process.
- **APTrace stays out of scope.** No part of this design depends on or touches APTrace; a future adapter may reuse the capability interface this HLD eventually specifies for capabilities (M2+), but that is not a dependency of anything described here.

**Note on future reuse (recorded here for durability):** M4G's resource-governance substrate (resource profiles, `usage_events`/reconciliation, the `resource_guard` circuit breakers, the operator control surface) is intended to be reused, not duplicated, by MODOK's forthcoming OODA-loop execution design — a future OODA controller should consume this substrate as its own resource governance rather than growing a second, parallel loop-governance subsystem with its own budgets/accounting/circuit-breakers. See `docs/llds/ctrl-resource-guard.md`'s own "Future reuse: OODA execution design" note and `MODOK-Evolution-Plan.md`'s M4G section.

**M4F realizes that reuse (`docs/adr/0017-evidence-driven-ooda-execution.md`), and is deliberately narrow.** Observe/Orient/Decide/Act are a descriptive lens over this plane's existing lifecycle (candidate-event consumption observes; `context_compiler` orients; `resource_guard` gates; the capability registry and worker adapters act) — not a second loop, a new state, or a new engine. The one genuinely new capability M4F adds is narrow: on a verification failure, deterministically recognize when the failure implicates evidence outside the run's current context and retrieve it — through the existing M4C retrieval ladder, never a new capability or an expanded authorization — before blindly retrying an unchanged worker call. A fixed response-to-action dispatch table existed before M4F; `resource_guard` has never done more than gate it, and M4F does not change that division. Context intelligence proper — evidence ranking, relevance scoring, and context-sufficiency assessment (the M3.5/M3.7 problem M4C's iterative retrieval never addressed) — is explicitly **not** solved by M4F; M4F.0/M4F.3 establish comparative baselines and determine, by measurement, what if anything that work should look like. Cumulative cross-issue learning is **not** served by a new controller-to-Quine write path: a MODOK-authored draft PR's body already contains a GitHub closing-keyword reference to its issue (`docs/llds/ctrl-draft-pr.md`'s `build_pr_body`), which the diagnostic plane's existing, already-built GitHub ingestion already turns into `CustomerIssue -[:RESOLVED_BY]-> Fix` on merge — no new write interface is introduced; M4F verifies this existing pathway rather than duplicating it.

## System Design

```text
                    GitHub (issues, labels, comments, PRs)
                                    │
                         existing MODOK GitHub
                         poll/webhook pipeline
                      (UNCHANGED — HLD Key Design
                       Decision #12's normalized
                            IngestEvent stream)
                                    │
                                    ▼
                    ┌───────────────────────────────┐
                    │   Diagnostic Memory plane      │   docs/high-level-design.md
                    │   (Quine graph, standing       │   — unaffected below this
                    │    queries, DRE, LLM gateway)  │   line, except for owning
                    │                                 │   the new Event Journal
                    │        Event Journal (NEW)      │   (ADR-0008) — small,
                    │   durable, append-only SQLite   │   mechanical, additive;
                    │   table; journal_seq per row;   │   see Major Components
                    │   written before the matching   │
                    │   poll-cycle cursor advances     │
                    └───────────────┬─────────────────┘
                                    │ read via `modok events --since-cursor N --json`
                                    │ and `modok <cmd> --json` generally (ADR-0002)
                                    │
   ┌────────────────────────────────┼─────────────────────────────────────┐
   │  MODOK Controller plane         │   docs/controller-high-level-design.md (this doc)
   │                                 ▼                                      │
   │                 Candidate-Event Consumer                              │
   │      (persistent cursor over the journal — efficiency only;           │
   │       correctness comes from the UNIQUE constraint below —            │
   │       excludes events authored by the controller's own bot            │
   │       identity; falls back to a reconciliation sweep if the           │
   │       journal shows a gap — ADR-0008)                                 │
   │                                 │                                      │
   │                                 ▼                                      │
   │              SQLite: candidate_events (admission_key UNIQUE)          │
   │                                 │                                      │
   │                                 ▼                                      │
   │        Authorization Gate — checked at 2 transitions + every          │
   │              capability/worker boundary (ADR-0009, finalized)         │
   │   (1) RECEIVED→AUTHORIZED: allowed repo/branch, label present,        │
   │       authorizing_actor classified human-or-not FIRST — no non-human  │
   │       actor ever qualifies, even if allowlisted by name; records     │
   │       issue_author vs authorizing_actor + pinned CONTENT HASH         │
   │   (2) AUTHORIZED→EXECUTING, and at every call boundary during        │
   │       EXECUTING/VERIFYING: re-check against LIVE GitHub state —       │
   │       revoked (label gone) → block at next safe boundary, preserve   │
   │       worktree, require fresh authorization to resume;                │
   │       stale (hash mismatch, or unverifiable) → BLOCKED, never        │
   │       executes on old OR new content                                  │
   │                                 │                                      │
   │                                 ▼                                      │
   │              SQLite: runs (RECEIVED → AUTHORIZED → ... )              │
   │                     leases · retries · attempt history                │
   │                                 │                                      │
   │           ┌─────────────────────┼─────────────────────┐              │
   │           ▼                                            ▼              │
   │   Deterministic capabilities                   Worker adapters        │
   │   (Git, LID/CLI-JSON reads,                     (oMLX via            │
   │    tests, validators — M2)                       `modok llm-complete │
   │           │                                       --json`, ADR-0011; │
   │           │                                       cloud workers — M5)│
   │           └─────────────────────┬─────────────────────┘              │
   │                                 ▼                                      │
   │              Transient work packet (bounded source content           │
   │               permitted here — ADR-0007; never persisted as          │
   │               content in the run ledger above)                        │
   │                                 │                                      │
   │                                 ▼                                      │
   │                   Isolated worktree + proposed patch                  │
   │                                 │                                      │
   │                                 ▼                                      │
   │                    Verification + policy gates                       │
   │                                 │                                      │
   │                                 ▼                                      │
   │     GitHub Reporter (controller's own bot identity) — 3-outcome       │
   │     check (FOUND / NOT_FOUND / UNCERTAIN) BEFORE every post/retry;    │
   │     only NOT_FOUND permits a write; UNCERTAIN (incl. ambiguous       │
   │     marker match) always blocks, never guesses (ADR-0010)             │
   │        acknowledgement / status / blocker / completion / PR link      │
   │                   (ADR-0005 — never the diagnostic plane's            │
   │                    "triggered"/"results" comments)                    │
   └─────────────────────────────────────────────────────────────────────┘
```

### Major components

**Event Journal** *(new on PR review — lives in `src/modok/`, diagnostic plane)* — a small, durable, append-only SQLite table, separate from Quine and from the controller's run ledger, written transactionally before the matching GitHub poll-cycle resource-type cursor advances. Exposed read-only through `modok events --project <slug> --since-cursor <N> --json`. This is the one piece of new code the diagnostic plane gains from this entire architecture — mechanical and purely additive, the same scale of change as Continuous CI Ingestion was to the GitHub poller (`docs/adr/0008-durable-event-journal.md`).

**Candidate-Event Consumer** — lives in the controller. Maintains a persistent cursor (`journal_seq` watermark) over the Event Journal for efficiency; correctness comes from the `UNIQUE` constraint on `admission_key` in its own `candidate_events` table, not from the cursor being exactly right — replaying any range, including an already-processed one, is always safe. Falls back to a bounded reconciliation sweep (reusing the same fast-path-plus-sweep-backstop shape the diagnostic plane already uses for File/Root-Cause Escalation) if the journal shows a gap past its retention floor. Excludes events authored by the controller's own bot identity (self-trigger prevention).

**Authorization Gate** — checked at two state-machine points plus continuously during execution, finalized on third review round (`docs/adr/0009-revision-specific-authorization.md`):

- **`RECEIVED → AUTHORIZED`**: evaluates project enrollment, triggering label, allowed branch, and — critically — classifies `authorizing_actor` by GitHub actor type before anything else. Self-authorization (the issue's own author authorizing it) is permitted **only** when that author is a human on the approved-operator allowlist; **no non-human actor — not the controller's own identity, not any other bot, App, or service account — ever qualifies as `authorizing_actor`, regardless of allowlist membership.** Records `issue_author` and `authorizing_actor` as distinct fields always, plus `authorization_evidence` (a pointer to the specific GitHub authorizing event) and a pinned issue-content hash (not a timestamp — content hashes don't false-positive on unrelated metadata changes).
- **`AUTHORIZED → EXECUTING`**, and again at **every capability/worker-call boundary during `EXECUTING`/`VERIFYING`**: re-validates against *live* GitHub state. Two independent failure modes, both fail-safe, both requiring a genuinely fresh authorizing event to recover from (never a reuse of the original):
  - *Revocation* (label now absent): **block at the next safe boundary** — no new capability/worker call or external side effect starts; work already in flight reaches its own next boundary; the worktree is preserved untouched for inspection; the run moves to `BLOCKED`.
  - *Staleness* (current content hash ≠ pinned hash, including when the original can't even be re-verified — API failure, deletion): treated identically to a confirmed material change. The run executes against neither the stale pinned content nor the new unauthorized content; it moves to `BLOCKED: stale authorization`. No attempt is made to classify "trivial" vs. "material" edits — any mismatch, or any inability to confirm there was no mismatch, blocks.

Policy configuration (allowed repos, label name, approved human operators) is operator-set data, not inferred.

**Run Ledger** — the SQLite database from `docs/adr/0003-sqlite-run-state.md`. Owns the state machine from `MODOK-Evolution-Plan.md` §4 (`RECEIVED → AUTHORIZED → PLANNING → READY → EXECUTING → VERIFYING → REVIEW_READY → COMPLETED`, with `REJECTED` / `BLOCKED` / `RETRY_WAIT` / `ESCALATED` / `FAILED` / `CANCELLED` branches — **`PLANNING`, `READY`, and `ESCALATED` are declared states with no transition edges today; reserved, not yet reachable, per `docs/llds/ctrl-run-ledger.md`**), leases, retry counters, authorization provenance fields (above), and durable publication keys for GitHub comments. Backup/retention/replay-safety specified in ADR-0003's addendum. M4C (`docs/adr/0015-bounded-iterative-context-retrieval.md`) adds a second, independent counter (`context_retrieval_count`) and a pointer-only `context_retrievals` activity table — no new state and no new edge in `TRANSITIONS`; a worker's `needs_more_context` resumes through the same `RETRY_WAIT → EXECUTING` edge a repair-retry already uses. M4G (`docs/adr/0016-cognitive-resource-governance.md`) adds a pinned `resource_profile`, per-run budget columns, a nullable `parent_run_id` extensibility stub (unused until M5), and a pointer/aggregate-only `usage_events` table reconciled against Bifrost's accounting — still no new state; budget exhaustion is a `BLOCKED` reason, not a new branch. M4F (`docs/adr/0017-evidence-driven-ooda-execution.md`) adds a pointer-only decision/outcome activity table, in the same spirit as `context_retrievals` — still no new state, no new edge.

**Resource Guard** *(new, M4G)* — consolidates what was previously five scattered checks across `execution.py`/`orchestrator.py` into one module, consulted at the same boundaries that already re-check authorization (ADR-0009): the three bounds M4C introduced (retrieval iterations, context size, wall-clock), unchanged, plus the assignment-level cumulative token/cloud budget (reconciled from Bifrost by correlation ID — missing/unverifiable usage fails closed, never "unlimited") and a repeated-identical-retrieval-request breaker, independent of the total iteration count. Also owns wiring the run ledger's existing, previously-unused lease mechanism into the orchestrator so one-in-flight-worker-call concurrency (CTRL-PROP-008) is structurally enforced rather than merely claimed. Operator budget-extension/pause/resume commands go through the existing `modok-controller` CLI and ADR-0009's human-operator-only allowlist — no new dashboard, no new authorization surface. See `docs/adr/0016-cognitive-resource-governance.md`.

**Capability Registry** (M2 scope; named here for completeness of the diagram, not specified in depth in this HLD) — versioned, statically-registered deterministic operations: repo/revision identity, git diff/history, LID arrow resolution via the CLI/JSON boundary, bounded text search, worktree management, test/lint/build runners. No capability is sourced from issue text or model output at registration time. M4F's contradiction-triggered re-orientation (below) adds no new capability to this set; a traceback-implicated file is requested through the existing `read_file` capability, resolved through the same path-containment check as any other retrieval.

**Decision/Outcome Ledger and contradiction-triggered re-orientation** *(new, M4F)* — a pointer-only activity table, beside `context_retrievals`, recording each dispatch decision's specific target (the uncertainty, acceptance criterion, or file the action is meant to resolve — never a generic label) and, once known, its outcome. Outcome classification is deliberately qualified, never a root-cause claim: `evidence_beyond_compiled_context` (a deterministic signal — today, a pytest traceback file path absent from the work packet's current `allowed_paths`/`references` — suggests further investigation may be useful; this states only that the reference was never compiled into this attempt's packet, never a claim about whether retrieving it is within the run's *authorized* investigation scope — that is decided separately, by the existing authorization/path-containment check at the moment retrieval is actually attempted, per `docs/adr/0017`), `evidence_outside_authorized_scope` (the candidate resolved `rejected` — outside the run's authorized worktree, including the common, non-adversarial case of a traceback frame in third-party/stdlib code — recorded as its own visible classification rather than silently folded into "nothing new to say," and never itself forcing a `BLOCKED` transition; a second independent-review round found the original design's conflation of this with `unresolved`/`duplicate` contradicted this ADR's own authorization language), `verification_failed_within_compiled_context` (the failure is within already-considered evidence), `target_criterion_verified` (the specific test tied to the decision's named target, **positively** confirmed passing via `pytest --junitxml=...` — added purely additively to the existing invocation, never inferred from absence off the failure list, which a real probe showed can also mean an unrelated file's collection error aborted the entire run — **and** the winning patch touched neither that test's own file nor a recognized pytest-config file, else the classification degrades to `target_criterion_unresolved` with a `verification_basis_modified` flag, confirmed sufficient to check only the current attempt's diff by verifying the worktree's unconditional per-attempt hard reset), `target_criterion_unresolved`, or `repeated_unproductive` (a same-target, no-new-evidence, no-changed-verification-fingerprint pattern measured against M4G's *existing* `max_repeated_identical_retrievals` threshold — an observability label only, now also distinguishing genuine stagnation from deterministic progress occurring without any retrieval). No classification accepts a model-reported confidence score as input. On `evidence_beyond_compiled_context`, the controller issues a targeted retrieval of the implicated reference through the existing M4C ladder — never expanding `allowed_paths` directly, never treating traceback text as anything but untrusted input to a narrow deterministic parser. Decision/outcome rows are identity-keyed to the run's own existing `retry_count`/`context_retrieval_count` pair under a `UNIQUE` constraint, reusing `usage_events`'s own idempotent-insert mechanism, not merely "complete at write time." The next attempt's actual incorporation of retrieved evidence is verified at the rendered-prompt level (`worker_adapter.build_worker_messages`), not only via ledger rows. First slice: plain pytest only. See `docs/adr/0017-evidence-driven-ooda-execution.md` (both addenda) and `docs/llds/ctrl-ooda-decision.md`/`docs/llds/ctrl-ooda-benchmark.md`.

**Worker Adapters** — M4 (oMLX, via a new `modok llm-complete --json` CLI command that wraps the diagnostic plane's existing gateway implementation rather than importing it — `docs/adr/0011`) and M5 (cloud workers, separately gated on verifying non-interactive invocation and usage policy). Workers propose; they never execute arbitrary commands or gain permissions for themselves. Workers consume **transient work packets**, which may legitimately contain bounded source content (ADR-0007) — distinct from the Run Ledger, which never does. M4C (`docs/adr/0015`) lets a worker's `needs_more_context` response retrieve additional evidence through the existing Capability Registry's read-only capabilities and resume — never a new capability, never a second executor, never the worker gaining any authority it didn't already have. **Known limitation (M4G):** a worker-call timeout today drops the client-side connection only; verified not to signal the backend (oMLX, or Bifrost's upstream) to stop an in-flight generation. The Resource Guard's circuit breakers stop the controller from requesting further calls, not backend computation already in flight, unless a genuine server-side cancel path is found and wired (`docs/adr/0016`) — this limitation is stated explicitly rather than assumed away.

**GitHub Reporter** — the controller's sole channel for execution-run comments, under its own bot identity, embedding a stable content-based marker and checking GitHub for that marker before every post or retry — never trusting its own local record alone to mean "this happened" (`docs/adr/0010-github-publication-reconciliation.md`, finalized third review round). The check has exactly three outcomes: `FOUND` (exact marker match — mark complete, don't write), `NOT_FOUND` (confirmed absent — the only outcome that permits a write), and `UNCERTAIN` (unreachable, rate-limited, or a partial/ambiguous marker match — always blocks; only the check itself may retry, bounded, never the write).

### CLI/JSON contract (ADR-0002, ADR-0011) — what this HLD requires of it

This plane depends on `retrieve --json`, `recall --json`, the new `events --json` (ADR-0008), and the new `llm-complete --json` (ADR-0011) all behaving as a *versioned* contract from here on, not an internal convenience:

- Each JSON payload carries an explicit schema/version marker (new requirement — currently absent on the existing two commands; to be added as part of closing this gap, not assumed to already exist).
- A non-zero exit code or malformed JSON is a capability failure the controller must handle explicitly (retry per policy, or `BLOCKED`), never silently ignored.
- A call that exceeds a controller-configured timeout is killed and treated as a failure, not left to hang a run's lease indefinitely.
- Backward compatibility: a minor schema addition (new optional field) must not break the controller; a breaking change requires a version bump the controller can detect and refuse rather than misparse.

This becomes its own small EARS spec family (`CLI-JSON-*`) rather than being assumed — see the LID structure proposal in the M0 review (now applied to `CLAUDE.md`).

### Pilot and rollout sequencing

`stagehand` is confirmed as the eventual pilot project (already enrolled, already the diagnostic HLD's stated first target) — but it is not the *first* thing the controller runs against. Before any authorized run ever touches a real enrolled repository, the full state machine (event journal → candidate consumer → authorization gate, both checks → run ledger → a no-op capability → GitHub Reporter against a disposable fixture repo) must be exercised end-to-end against an isolated, synthetic fixture — not `stagehand`, not any real project — with zero risk to real repository state or real GitHub issues. This is M1.4 (the deterministic no-op run) and M2's gate ("a synthetic deterministic change can be tested in an isolated fixture worktree") read together as an explicit sequencing requirement, not two independent checkboxes: fixture-based proof of the mechanism comes first, `stagehand` comes after, and a real worker-driven change (M4) comes only once both have passed.

## Key Design Decisions

1. **Separate plane, separate process, same repo.** See `docs/adr/0001-controller-plane-separation.md`.
2. **CLI/JSON over MCP for now.** See `docs/adr/0002-cli-json-service-boundary.md`.
3. **SQLite over Beads/Quine for run state**, with explicit backup/retention/replay-safety. See `docs/adr/0003-sqlite-run-state.md`.
4. **Detection and authorization are separate steps, connected by a durable idempotent table.** See `docs/adr/0004-event-handoff-and-authorization.md`.
5. **Disjoint GitHub comment ownership per plane.** See `docs/adr/0005-github-reporting-split.md`.
6. **No numeric resource caps until measured; one worker in flight at a time until then.** See `docs/adr/0006-resource-governance.md`.
7. **Pointers only in durable state; bounded source content permitted only in transient work packets.** See `docs/adr/0007-pointer-first-execution-plane.md`.
8. **Challenge complexity; prefer deterministic mechanisms over LLM calls.** Every decision above picks the mechanical option (idempotent `INSERT ... ON CONFLICT`, a SQLite lease, a label-and-actor policy check, a content-marker reconciliation check) over an LLM-mediated one wherever a deterministic mechanism fully solves the problem. LLM calls enter only at the worker-adapter boundary (M4+), proposing patches the controller still validates mechanically — consistent with MODOK's own "LLM output is a proposal" invariant, extended to this plane.
9. **Event detection must be durable, not merely idempotent.** An in-memory subscription to an already-normalized event stream is not sufficient — the diagnostic plane now owns a durable, append-only journal, with the controller's cursor serving efficiency only, never correctness. See `docs/adr/0008-durable-event-journal.md`.
10. **Authorization is actor-attributed, revision-pinned, and re-checked before execution, not just at intake.** See `docs/adr/0009-revision-specific-authorization.md`.
11. **A local SQLite publication key alone cannot guarantee an external side effect happened exactly once.** Stable content-based identifiers plus reconciliation-before-retry close that gap. See `docs/adr/0010-github-publication-reconciliation.md`.
12. **Gateway reuse happens through the CLI boundary, not a direct import** — and cross-plane oMLX contention is a measured, not assumed, risk. See `docs/adr/0011-llm-gateway-reuse-and-cross-plane-resource-contention.md`.
13. **Bifrost is an optional, additive gateway backend; the controller's worker-adapter contract and its sole authority over model selection, authorization, escalation and task execution are unchanged.** Accounting and budget enforcement sit in the diagnostic-plane gateway and Bifrost's own embedded SQLite store, never in the controller's run ledger; a gateway/accounting failure fails closed rather than silently permitting an unauthorized cloud call. Supersedes M4D's LiteLLM/Postgres backend. See `docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md`.
14. **A worker's `needs_more_context` resumes through the existing `RETRY_WAIT` edge, never a new state, a new executor, or an in-process loop.** Iterative retrieval is bounded by its own independent counter and recorded, pointer-only, in a new execution-ledger table; exhausting its bound, the context-size budget, or the run's wall-clock limit fails closed to `BLOCKED`, never an unverified change. See `docs/adr/0015-bounded-iterative-context-retrieval.md`.
15. **Resource budgets are configurable per assignment, accounted cumulatively across restarts, and checked centrally — not five scattered hardcoded constants.** A run resolves and pins one operator-configured resource profile at `AUTHORIZED→EXECUTING`; cumulative token/cloud usage is reconciled from Bifrost's own accounting by correlation ID, never trusted from a worker's self-report, and missing/unverifiable usage data fails closed exactly like CTRL-PROP-018's existing gateway check rather than defaulting to unlimited. Budget exhaustion reuses the existing `BLOCKED` state with a dedicated reason — no new run-ledger state, though one new, narrowly-gated transition edge (`BLOCKED → EXECUTING`, reachable only via an authorized budget extension for that specific run) lets a budget-exhausted run resume in place; every other cause of `BLOCKED` remains exactly as unresumable as before. The one-in-flight-worker-call concurrency bound Decision #6 claimed is enforced by the lease mechanism is, as of this decision, actually wired to be true. See `docs/adr/0016-cognitive-resource-governance.md` (amends #6, #12, #13).
16. **OODA is a lens over the existing lifecycle, not a second loop; resource governance gates actions, it does not select them.** `resource_guard` (Decision #15) answers "may this proceed" — it was never, and is not now, a mechanism for choosing which action is most useful given current evidence. The one new selection mechanism M4F adds is narrow and deterministic: a verification failure whose traceback implicates evidence outside the run's current context triggers a targeted retrieval of that evidence (reusing the existing M4C ladder) instead of an unchanged blind retry — recorded in a new pointer-only decision/outcome table using an epistemically-qualified outcome taxonomy that never asserts a root-cause conclusion from a single deterministic signal, and never accepts a model-reported confidence score as evidence. No new run-ledger state, no new capability type, no new controller-to-Quine write path (an existing GitHub closing-keyword reference in every controller-authored PR body already lets the diagnostic plane's existing ingestion serve cross-issue cumulative learning on merge). Context-intelligence proper (evidence ranking, relevance, sufficiency) is explicitly retained as an open objective, not claimed solved by this decision. See `docs/adr/0017-evidence-driven-ooda-execution.md`.

## Success Metrics

Mirrors the Goals section as falsifiable claims, in the same style as the diagnostic plane's existing Success Metrics. The full set of critical invariants is tracked in `docs/controller-property-register.md`; the following are the headline, human-readable versions:

- A crash or restart mid-run resumes from the last committed state transition or reports `BLOCKED` for reconciliation — never silently retries a side effect already performed — falsified by any duplicate commit, comment, or PR across a controlled crash/restart test.
- Duplicate or out-of-order delivery of the same GitHub event, including a replay of the event journal from an arbitrary earlier cursor, produces exactly one row in `candidate_events` and at most one run — falsified by any test that produces two runs from one admission key (CTRL-PROP-001–003).
- An unauthorized issue (wrong repo, non-human actor regardless of allowlist, missing label) produces no run and no GitHub comment from the controller; a revoked label halts further dispatch at the next safe boundary and preserves the worktree rather than aborting or continuing; an issue edited after authorization (any content-hash mismatch, or an unverifiable comparison) blocks rather than executing against either the stale or the new content — falsified by any observed authorization bypass, any run that executes after revocation or a content mismatch, or any non-human actor ever recorded as `authorizing_actor` (CTRL-PROP-005, 006, 010).
- A GitHub comment or PR is never created twice for the same `(run_id, milestone)`, including across a crash that occurs after the GitHub API call succeeds but before the local record commits, and a write is never attempted while its reconciliation check is `UNCERTAIN` (including an ambiguous marker match) — falsified by any duplicate found during a crash-after-send injection test, or any write observed before its check resolved to `NOT_FOUND` (CTRL-PROP-007).
- Disabling or killing the controller process entirely leaves the diagnostic plane's existing test suite and a live standing-query fixture passing unchanged — falsified by any diagnostic-plane regression attributable to the controller's presence, absence, or the new Event Journal writer specifically (CTRL-PROP-009).
- The controller's run ledger, inspected directly, contains no full ticket body, file content, or model transcript — only pointers and status; a transient work packet, inspected *during* a run, legitimately does contain bounded source content and this is not a violation — falsified by finding durable content in the ledger, or by a packet's construction not being traceable back to a pointer.
- A worker's repeated `needs_more_context` requests never exceed the configured retrieval-iteration, context-size, or wall-clock bound before the run fails closed to `BLOCKED`; a crash/restart between a retrieval being recorded and the next resumption neither loses nor duplicates that retrieval — falsified by any run observed exceeding a configured bound, or any retrieval missing/doubled after an injected crash (M4C, `docs/adr/0015`).
- An assignment's cumulative inference/cloud-spend budget, once exhausted, fails the run closed to `BLOCKED: budget_exhausted` and is never silently exceeded by repeated requests, retries, restarts, or a controller-process change; reconciled usage against Bifrost's own accounting never double-counts the same log row across a reconciliation replay or restart; an unauthorized actor can neither extend a budget nor trigger cloud-budget escalation — falsified by any run observed exceeding its configured assignment budget, any usage total that changes without a new real call having occurred, or any budget extension/escalation recorded without a human operator on the allowlist as its authorizing actor (M4G, `docs/adr/0016`).
- When a verification failure's traceback implicates a file outside the run's current context, the controller retrieves it through an existing, authorized capability and a specific test tied to the targeted decision genuinely executes and transitions from failing to passing in the existing, unnarrowed verification run — never a specially-scoped, skipped, or deselected check manufacturing that result; no decision/outcome record is lost, duplicated, or silently skipped across a crash/restart; no outcome classification asserts a root-cause conclusion or accepts a model-reported confidence score — falsified by any redirected action that expands a run's writable paths or authorization, any "verified" classification whose underlying test did not genuinely execute, or any decision/outcome record inconsistency observed after an injected crash (M4F, `docs/adr/0017`).

## References

- `docs/high-level-design.md` — the Diagnostic Memory plane this plane depends on, and the new owner of the Event Journal
- `docs/adr/` — every decision this HLD cites
- `docs/controller-property-register.md` — critical invariants (MAPS property-discovery pass)
- `MODOK-Evolution-Plan.md` — the roadmap this HLD's M1+ scope is drawn from
- `docs/llds/mcp-server.md` — the deferred alternative service boundary
