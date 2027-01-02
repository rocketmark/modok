# MODOK Controller — Critical Invariants (MAPS Property Register)

*Originated at the M0 architectural review; extended during M1 (properties 001–010) and M2 (properties 011–017). Mutated in place as the controller plane grows — this is a living register, not a per-milestone snapshot.*

## Scope of this pass

This is a **Phase 1/2-level property-discovery register**, produced at the M0 architectural-review stage per the `maps` skill, scoped to "identify critical architectural invariants" as requested — not a full MAPS evidence-selection pass. No LLD or code exists yet for this plane (that is M1–M2 work), so the full property-register template's evidence-coverage and structural-argument-discharge fields are not meaningful yet: there is nothing to discharge evidence against. Those fields are correctly empty below.

**Clarified on third review round — this is not the same thing as deferring to M6.** "Defer proof integration as a runtime feature until M6" (the Evolution Plan's own language, and this project's existing MAPS/LAPS integration convention) refers specifically to **formal proof** — LAPS, building a proof-checker into the pipeline as a verification capability. It does not mean the critical invariants below go unverified until M6. **Evidence design for each property below is required in its owning LLD, before that milestone's implementation — not deferred.** Concretely: CTRL-PROP-001/002's evidence design belongs in M1.2a/M1.2b's LLD, written before that code; CTRL-PROP-003/004 in M1.3's LLD; CTRL-PROP-005/006/010 in M1.1/M1.3's LLD; CTRL-PROP-007 in M1.5's LLD; CTRL-PROP-008 in M4's LLD; CTRL-PROP-009 holds trivially today and becomes a regression gate once M1.2a lands. None of this is testing deferred to M6 — it is ordinary tests-first LID discipline (HLD → LLD → EARS → tests → code), applied to properties MAPS identified as safety-critical rather than left implicit. M6 is only about whether a *formal, mechanically-checked proof* is eventually built for any of these — a strictly higher bar than the test-based evidence this register requires at each owning milestone.

Each property below uses a trimmed field set adequate for architecture-level identification: Claim, Quantifiers, Property class, Authority/basis, Consequence if false, Downstream dependencies, Priority, and Disposition. "Evidence design" below names where and when (not "whether," and not "eventually at M6") each property's test-based evidence gets designed.

## Register

### CTRL-PROP-001: Event durability

- **Behavioral segment:** Event handoff (diagnostic plane → controller)
- **Claim:** No candidate-triggering GitHub event is permanently lost between diagnostic-plane ingestion and controller consumption, across any single crash of either plane.
- **Quantifiers:** For every ingested event matching the trigger condition, across any sequence of crashes/restarts of either process.
- **Property class:** Durability / no-loss invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0008-durable-event-journal.md`.
- **Consequence if false:** A human adds the trigger label; nothing ever happens; no error is visible anywhere. The most dangerous failure mode in this system — silent non-execution looks identical to "nothing to do."
- **Downstream dependencies:** CTRL-PROP-002, CTRL-PROP-003.
- **Priority:** High.
- **Disposition:** Candidate — architecture specified, no implementation yet. Evidence design required at M1.2a's LLD, before M1.2a's code.
- **Evidence design:** Required at the event-journal LLD (M1.2a), written before that milestone's implementation. Will need at minimum a crash-injection test (kill the controller mid-consumption, verify no event is missed on restart) and a crash-injection test on the producer side (kill the diagnostic-plane poller between journal write and cursor advance), plus explicit coverage of the three `events --since-cursor` outcomes from ADR-0008 (normal, `gap_detected`, `invalid_cursor`).

### CTRL-PROP-002: Idempotent event consumption

- **Behavioral segment:** Event handoff
- **Claim:** Replaying any range of the event journal — including an already-processed range, including from a reset cursor — produces no more than one `candidate_events` row per admission key.
- **Quantifiers:** For any journal range, for any number of replays.
- **Property class:** Idempotency.
- **Authority:** SPECIFIED — basis: `docs/adr/0008`, `docs/adr/0003` (`UNIQUE` constraint).
- **Consequence if false:** Duplicate runs for the same authorized request.
- **Downstream dependencies:** CTRL-PROP-003.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.2b's LLD, before M1.2b's code.
- **Evidence design:** Required at M1.2b's LLD. A direct, mechanically checkable claim once the schema exists — a property-based test replaying arbitrary journal windows against a fresh `candidate_events` table is a natural fit (`hypothesis`, already a dev dependency).

### CTRL-PROP-003: At-most-one authorized run per admission key

- **Behavioral segment:** Run ledger
- **Claim:** For any admission key, at most one run ever reaches `AUTHORIZED`.
- **Quantifiers:** For every admission key, for the lifetime of the run ledger.
- **Property class:** Idempotency / state invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0003`, `docs/adr/0004`.
- **Consequence if false:** Two conflicting executions against the same issue/revision — e.g., two draft PRs for one authorized request.
- **Downstream dependencies:** All execution-phase properties.
- **Priority:** High.
- **Disposition:** Candidate.
- **Evidence design:** Deferred to M1.3's LLD.

### CTRL-PROP-004: State-machine transition validity

- **Behavioral segment:** Run ledger
- **Claim:** A run's state only ever transitions along an edge defined in the state diagram (`MODOK-Evolution-Plan.md` §4); no run occupies two terminal states; `EXECUTING` is never entered without a recorded `AUTHORIZED` transition carrying non-null authorization evidence **somewhere in the run's history** — M4G's `BLOCKED -> EXECUTING` resumption edge re-enters `EXECUTING` without a *new* `AUTHORIZED` transition, but only for a run that already carries `authorization_evidence` from its one and only original authorization; it is never itself a path to `EXECUTING` for a run that was never authorized.
- **Quantifiers:** For every run, for every transition.
- **Property class:** State-machine / safety invariant.
- **Authority:** SPECIFIED — basis: Evolution Plan §4, `docs/adr/0009`, `docs/adr/0016` (M4G's narrow amendment).
- **Consequence if false:** Work executes without a recorded authorization — the central safety property of the whole plane.
- **Downstream dependencies:** CTRL-PROP-005, CTRL-PROP-006, CTRL-PROP-010.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.3's LLD.
- **Evidence design:** Required at M1.3's LLD. A natural fit for a small explicit transition-table check plus property-based random-walk testing once the state machine is coded.

### CTRL-PROP-005: Authorization requires a human operator, never a non-human actor

- **Behavioral segment:** Authorization gate
- **Claim:** A run reaches `AUTHORIZED` only with a recorded `authorizing_actor` that (a) is classified as human (via GitHub actor-type metadata, never assumed) and (b) is on the approved-operator allowlist, and only with `authorization_evidence` pinned to a specific issue-content hash. `issue_author` and `authorizing_actor` are recorded as distinct fields regardless of whether they happen to be the same person.
- **Quantifiers:** For every run that reaches `AUTHORIZED`, including every non-human actor type (bot, GitHub App, service account) regardless of allowlist membership.
- **Property class:** Authorization / provenance invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (finalized third review round).
- **Consequence if false:** Either cannot distinguish "a maintainer approved this" from "the issue's author asked for it" after the fact, or — more seriously — an agent/bot/service identity authorizes its own execution, which is the specific failure this property exists to rule out unconditionally.
- **Downstream dependencies:** CTRL-PROP-006, CTRL-PROP-010.
- **Priority:** High.
- **Disposition:** Candidate — resolved on third review round (self-authorization permitted only for human operators; no non-human actor ever qualifies). Evidence design required at M1.1/M1.3's LLD.
- **Evidence design:** Required at M1.1/M1.3's LLD. Must include a specific adversarial case: an actor that is the issue's author, is on the allowlist by name, but is typed as a bot/App — must still fail the check.

### CTRL-PROP-006: Authorization revocation blocks at the next safe boundary and requires fresh re-authorization

- **Behavioral segment:** Authorization gate
- **Claim:** If the triggering label is absent when the `AUTHORIZED → EXECUTING` check runs, the run does not enter `EXECUTING`. If revocation is detected during `EXECUTING`/`VERIFYING`, no new capability/worker call or external side effect is initiated after detection, the worktree is preserved unmodified, and the run transitions to `BLOCKED`; resuming requires a genuinely new authorizing event (re-evaluated against current content), never a reuse of the original.
- **Quantifiers:** For every run, at every capability/worker-call boundary during `EXECUTING`/`VERIFYING` — not merely at phase transitions — and for every subsequent attempt to resume a revoked run.
- **Property class:** Authorization / safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (finalized third review round: block-at-next-safe-boundary).
- **Consequence if false:** A human revokes authorization and the controller either executes anyway, or silently resumes on the stale original authorization once the label is briefly re-added — both are "no execution without *current* human authorization" violations.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate — resolved on third review round. Evidence design required at M2's (worktree/execution) LLD, since this check sits at the capability-execution boundary.
- **Evidence design:** Required at M2's LLD. Must include: revocation mid-call does not start a new call; the worktree is bit-for-bit unchanged after a revoked run is inspected; resuming after revocation re-runs the full authorization check rather than trusting a cached "was authorized" flag.

### CTRL-PROP-010: Material issue-content change invalidates authorization

- **Behavioral segment:** Authorization gate
- **Claim:** At the `AUTHORIZED → EXECUTING` check, if the issue's current content hash does not match `authorization_evidence`'s pinned hash — for any reason, including the original revision being unreconstructable (API failure, deletion) — the run does not execute against either the stale pinned content or the new content. It transitions to `BLOCKED: stale authorization` and requires a fresh authorizing event, evaluated against current content.
- **Quantifiers:** For every run, at the `AUTHORIZED → EXECUTING` check, for any content hash mismatch including an unreconstructable comparison.
- **Property class:** Authorization / safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0009` (added third review round).
- **Consequence if false:** Work executes against a request that was never actually authorized in its current form — e.g., an issue's scope was edited after a maintainer approved the original text, and the controller proceeds on the (now-different) authorized understanding, or silently on the new unauthorized one.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.3's LLD.
- **Evidence design:** Required at M1.3's LLD. Must include: a whitespace-only edit still fails the hash comparison and still blocks (no materiality judgment is performed); a GitHub API failure during the comparison blocks exactly like a confirmed mismatch, not like a confirmed match.

### CTRL-PROP-007: External side effects are not duplicated across retry/crash, and an uncertain check never permits a write

- **Behavioral segment:** GitHub Reporter
- **Claim:** No GitHub comment or PR is created twice for the same `(run_id, milestone)` under any single retry, restart, or crash-after-send scenario. A write is attempted only when its preceding reconciliation check resolves to exactly `NOT_FOUND`; any `UNCERTAIN` result (including a partial/ambiguous marker match, not only a hard API failure) blocks the write unconditionally rather than defaulting to either proceed-and-risk-duplication or skip-and-risk-silent-loss.
- **Quantifiers:** For every `(run_id, milestone)` pair, across any number of retries or restarts, and for every reconciliation check outcome including ambiguous ones.
- **Property class:** Idempotency / external side-effect invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0010` (finalized third review round: the three-outcome `FOUND`/`NOT_FOUND`/`UNCERTAIN` check).
- **Consequence if false:** A human-facing GitHub issue fills with duplicate status comments or duplicate PRs — the most visible possible failure to the actual human in the loop — or, if the uncertain-outcome handling is wrong, a missed publication is silently never retried.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M1.5's LLD.
- **Evidence design:** Required at M1.5's LLD. Will need: a crash-after-send injection test (simulate the API call succeeding but the process dying before local commit); a partial/ambiguous-marker test (a comment exists with a truncated or edited marker — must resolve `UNCERTAIN`, never `FOUND` or `NOT_FOUND`); a bounded-retry test confirming the write is never attempted while any check attempt is outstanding or unresolved.

### CTRL-PROP-008: Bounded local inference concurrency

- **Behavioral segment:** Resource governance
- **Claim:** The controller never issues more than one in-flight `llm-complete` (oMLX) call, regardless of how many runs are simultaneously `EXECUTING`.
- **Quantifiers:** At every instant, across all concurrently executing runs.
- **Property class:** Resource isolation invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0006`, `docs/adr/0011`.
- **Consequence if false:** Unbounded memory pressure on a 24 GB shared machine; unmeasured, unpredictable latency; potential OOM affecting the diagnostic plane too.
- **Downstream dependencies:** none.
- **Priority:** Medium, **raised to High during the M4G review (2027-01-01):** this claim was intended to be "enforced structurally by the lease mechanism," but reviewing the actual checkout for M4G found `acquire_lease`/`release_lease` (`run_ledger.py`) have zero callers outside their own tests — the property is currently false, not merely unevidenced, despite M4/M4C both implicitly relying on the claim being true.
- **Disposition:** Resolved, with a precision correction found while writing M4G's own tests (`docs/adr/0016-cognitive-resource-governance.md`, `docs/specs/ctrl-orchestrator.md` `CTRL-ORCH-012`–`014`). `orchestrator._advance_run` now acquires/releases the run ledger's lease around every `EXECUTING`-phase dispatch — but the lease is keyed **per `run_id`** (a column on that run's own row), not a global semaphore, so what it actually and only protects against is a *second, concurrent controller process* double-dispatching the *same* run. The literal claim's second half ("regardless of how many runs are simultaneously `EXECUTING`") holds for a different, simpler reason: `run_cycle`'s own `for` loop drives every candidate run sequentially, with no threading/async parallelism anywhere in this module (`docs/adr/0006`'s "single controller process, sequential execution through M7") — cross-run concurrency was never possible in the first place, lease or no lease. Stating both halves precisely, rather than letting "enforced structurally by the lease mechanism" imply the lease alone bounds cross-run concurrency, is the fix this review round made.
- **Evidence design:** `CTRL-ORCH-012`/`013` (lease acquire/release wiring) and `CTRL-ORCH-014` (a foreign, unexpired lease on a run_id blocks a second `_advance_run` call for that same run, simulating a second process) — against the real orchestrator, not a mock of the lease functions. No test claims a cross-run concurrency cap beyond what sequential iteration already guarantees by construction.

### CTRL-PROP-009: Diagnostic-plane independence from the controller

- **Behavioral segment:** Cross-cutting (plane separation)
- **Claim:** Disabling, crashing, or never starting the controller process produces no change in the diagnostic plane's existing test-suite results or standing-query behavior.
- **Quantifiers:** For every diagnostic-plane test and every standing-query scenario, with the controller in any state (absent, crashed, running).
- **Property class:** Isolation / independence invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0001`.
- **Consequence if false:** The entire premise of plane separation (this review's central decision) is false in practice, regardless of what the documents say.
- **Downstream dependencies:** all properties above, transitively — this is the property that makes the others "safe to get wrong" in the sense that even a broken controller can't take the diagnostic plane down with it.
- **Priority:** High.
- **Disposition:** Candidate. This is the one property that's partially checkable *today*, with zero new code: rerunning the existing 1317-test diagnostic-plane suite with the (not-yet-existent) controller simply absent trivially holds by construction right now. It becomes a real regression check once the controller exists and could theoretically be made to interfere (e.g. via the new event-journal writer added to `src/modok/` by ADR-0008).
- **Evidence design:** A regression-suite re-run gate, triggered whenever controller-adjacent code touches `src/modok/` (the journal writer specifically) — required at M1.2a's LLD (the mechanism, "run the existing suite," already exists; what M1.2a's LLD must add is the trigger wiring).

## M2 properties (added during M2 — Deterministic Capability Registry and Execution Sandbox)

**Unlike the M1 properties above, every one of these is already Evidence summary: example-tested — not "required at the owning LLD," because M2's LLDs and code were written together with this register, not in advance of it.** Several were verified empirically against this machine *before* any implementation code was written at all (CTRL-PROP-013), specifically because the claim could not safely be assumed true from documentation alone.

### CTRL-PROP-011: No command-injection surface anywhere in the capability layer

- **Behavioral segment:** Capability contract (M2.1) and every capability built on it
- **Claim:** No capability registered through `CapabilityRegistry`, or any function it calls, ever constructs a shell command string from caller-supplied input; every subprocess invocation uses an argv list with `shell=False` (the default), and `run_approved_command`'s caller-supplied `policy_name` is only ever used as a dict key, never concatenated into a command.
- **Quantifiers:** For every registered capability, for every call.
- **Property class:** Safety / injection-impossibility invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-capability.md`, `docs/llds/ctrl-sandbox.md`.
- **Consequence if false:** A capability call becomes a shell-injection vector the moment any upstream caller (eventually, M4's worker adapters) passes through less-trusted text.
- **Downstream dependencies:** Every M2 capability; the entire premise of "capabilities, not arbitrary commands" from M2.1.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested — `test_unapproved_command_returns_error_without_subprocess` (an attacker-shaped `policy_name` resolves to an error, never a subprocess call) plus structural review (every `subprocess.run` call site in `read_only.py`/`sandbox.py` passes a list, never a formatted string).
- **Residual gaps:** none currently identified.

### CTRL-PROP-012: Path containment holds for every file-touching capability

- **Behavioral segment:** `path_safety` (shared), `read_file` (M2.2), worktree manager (M2.3)
- **Claim:** `read_file` and the worktree manager never read or write outside their declared base directory, even via a `..` segment or a symlink pointing outside.
- **Quantifiers:** For every candidate path, including symlinked ones.
- **Property class:** Safety / containment invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-path-safety.md`.
- **Consequence if false:** A capability reads or writes arbitrary filesystem locations outside the repository/worktree it was scoped to.
- **Downstream dependencies:** `read_file`, `cleanup_worktree`.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested against a real symlink escape (`test_symlink_escape_raises`, `test_read_file_escape_raises`) and a forged `WorktreeHandle` pointing outside `worktrees_root` (`test_cleanup_rejects_path_outside_worktrees_root`) — not merely a `..`-string check.
- **Residual gaps:** none currently identified.

### CTRL-PROP-013: Network denial under the sandbox is real, not asserted

- **Behavioral segment:** `sandbox.run_sandboxed` (M2.4)
- **Claim:** A command run under `SandboxPolicy(deny_network=True)` cannot complete an outbound network connection that would otherwise succeed.
- **Quantifiers:** For any outbound connection attempt, on macOS (the only implemented platform — see CTRL-PROP non-existent-elsewhere note below).
- **Property class:** Safety / isolation invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-sandbox.md`, empirically verified on this machine both before writing `sandbox.py` (manual `sandbox-exec` probing) and after (automated test).
- **Consequence if false:** A sandboxed build/test script could exfiltrate data or fetch/execute remote content the controller never intended to permit.
- **Downstream dependencies:** `run_approved_command`, and anything M4+ eventually runs through the sandbox.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested with a differential pair — `test_network_denied_blocks_real_connection` (fails under the sandbox) and `test_network_succeeds_when_not_denied_baseline` (the identical connection attempt succeeds unsandboxed on this same machine) — so the denial test cannot be a false positive from an unrelated network outage.
- **Residual gaps:** Verified on this specific machine (Apple Silicon Mac mini, this macOS version) only; not verified on a different macOS version or hardware. Owner/revisit trigger: re-verify if the deployment machine ever changes.

### CTRL-PROP-014: Sandboxed subprocesses never receive an unlisted environment variable

- **Behavioral segment:** `sandbox.run_sandboxed` (M2.4)
- **Claim:** A sandboxed command's environment contains only variables named in `ALLOWED_ENV_VARS`; any other variable set in the calling process's environment (in particular, any credential) is absent.
- **Quantifiers:** For every environment variable in the calling process, for every sandboxed call.
- **Property class:** Safety / secret non-passthrough invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-sandbox.md` (allowlist, not denylist, chosen specifically so this holds for secrets that don't exist yet, not just known ones).
- **Consequence if false:** A repository's own untrusted test/build script could read and exfiltrate the controller's own credentials (e.g. `MODOK_CONTROLLER_GITHUB_TOKEN`) simply by printing its environment.
- **Downstream dependencies:** `run_approved_command`.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested — `test_env_allowlist_excludes_unlisted_secret` sets a real fake-secret env var in the test process and confirms it is absent from the sandboxed command's actual captured output (`env`), not merely absent from a mocked call's arguments.
- **Residual gaps:** none currently identified.

### CTRL-PROP-015: Worktree creation/removal never mutates the shared checkout

- **Behavioral segment:** Worktree manager (M2.3)
- **Claim:** `create_worktree`/`cleanup_worktree` never change the shared checkout's own working tree or index — its `git status --porcelain` output is identical before and after.
- **Quantifiers:** For every worktree create/cleanup cycle.
- **Property class:** Safety / isolation invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-worktree.md`, verified manually against a real repository before any code was written, then re-verified by an automated test.
- **Consequence if false:** Isolated execution isn't actually isolated — work in a "disposable" worktree could corrupt the real checkout the controller is supposed to never touch directly.
- **Downstream dependencies:** Everything M4+ eventually executes inside a worktree.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested — `test_shared_checkout_status_unchanged_after_create` compares `git status --porcelain` byte-for-byte before and after, against a real repository.
- **Residual gaps:** none currently identified.

### CTRL-PROP-016: The capability registry is closed — no dynamic registration path exists

- **Behavioral segment:** `capability.CapabilityRegistry` (M2.1)
- **Claim:** The only way a name becomes callable through a `CapabilityRegistry` instance is an explicit `.register(spec, fn)` call made by code at import time (`register_into` in each capability module); there is no `eval`, no string-keyed dynamic import, and no path by which a name derived from issue text or model output could add itself to the registry.
- **Quantifiers:** For every `CapabilityRegistry` instance, for its entire lifetime.
- **Property class:** Safety / closed-system invariant.
- **Authority:** SPECIFIED — basis: `docs/llds/ctrl-capability.md`.
- **Consequence if false:** The entire "no arbitrary commands sourced from issues or model output" premise of M2.1 is false regardless of how careful any individual capability's own code is.
- **Downstream dependencies:** Every capability in the system, present and future.
- **Priority:** High.
- **Disposition:** Approved. **Evidence summary:** example-tested (`test_registries_do_not_share_state`, `test_register_twice_raises`) plus structural review — grepping this codebase for `eval(`, `exec(`, or `importlib` in `capability.py` and every `capabilities/*.py` module finds none.
- **Residual gaps:** none currently identified.

### CTRL-PROP-017: Capability output artifacts stay outside Quine and bounded

- **Behavioral segment:** `capability.CapabilityResult` (M2.1/M2.5), `sandbox.run_sandboxed`'s output handling (M2.4)
- **Claim:** A `CapabilityResult`'s `stdout_excerpt`/`stderr_excerpt` are always truncated to a declared byte bound and redacted before being returned; nothing in the capability layer writes to Quine (extending CTRL-PROP-009's plane-independence claim specifically to M2's new code, not just M1's).
- **Quantifiers:** For every `CapabilityResult` produced by a sandboxed call.
- **Property class:** Pointer-first / resource-bound invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0007-pointer-first-execution-plane.md`, `docs/llds/ctrl-redaction.md`.
- **Consequence if false:** A single large or secret-laden capability result could balloon the run ledger or leak a credential into durable state.
- **Downstream dependencies:** `work_packet.save_work_packet` (M3.5) — the first real persistence path for bounded content outside Quine; a future artifact-storage mechanism for raw `CapabilityResult`s themselves remains unbuilt.
- **Priority:** Medium.
- **Disposition:** Approved. **Evidence summary:** example-tested (`test_output_truncated_and_redacted`) against a real sandboxed subprocess, not a mocked result object; the pointer-first persistence claim specifically is now also example-tested against a real SQLite write path (`test_save_raises_and_writes_nothing_when_over_byte_ceiling`, `controller/tests/test_work_packet.py`), not assumed from absence.
- **Residual gaps:** Gap: `save_work_packet`'s bound is enforced on the serialized `WorkPacket` (objective, acceptance criteria, references, etc.), not on a raw `CapabilityResult` directly — no mechanism persists a bare `CapabilityResult` yet, so that narrower claim stays untested until something does. Type: design missing. Disposition: resolve through LID/design if a later milestone persists `CapabilityResult`s directly rather than only as packet references. Owner/revisit trigger: when that mechanism is first built.

## M4D properties (added during M4D — Managed Deployment and Inference Infrastructure; CTRL-PROP-018 rewritten during M4D-R for Bifrost, property unchanged)

### CTRL-PROP-018: Gateway/accounting failure never silently permits an unmetered or unauthorized cloud call

- **Behavioral segment:** LLM Gateway (diagnostic plane), Bifrost backend integration (M4D-R; supersedes M4D's LiteLLM integration — the property itself is unchanged, only the mechanism backing it)
- **Claim:** If Bifrost's own accounting/budget check cannot be positively confirmed (not merely "the gateway answers `/health`", and not merely "the virtual key's `budgets` array happened to come back empty" — both are treated as unconfirmed, never as "unlimited"), no call proceeds through that backend. Independently of Bifrost's self-reported state, MODOK's own conservative admission ceiling must also permit a cloud-capable route before it is attempted — Bifrost's accounting is corroborating evidence, never the sole authority.
- **Quantifiers:** For every `complete()` call routed through an `accounting="bifrost"` backend, for every combination of Bifrost reachable/unreachable, quota-endpoint-erroring, and budget-array-empty/confirmable/exhausted.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md` (supersedes `docs/adr/0012-litellm-optional-gateway-and-postgres-accounting.md`, which established this property for LiteLLM).
- **Consequence if false:** Unmetered or unauthorized cloud spend proceeds because a health check — or an empty-but-unconfirmed budget array — was mistaken for proof of working budget enforcement. The empty-array ambiguity was found live during M4D-R's own dependency preflight (a virtual key with no budget attached returns the same empty `budgets` array a broken check would), not assumed safe.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Resolved. Evidence landed at the LLM Gateway LLD's M4D-R section (`tests/test_llm_gateway.py`'s `LLM-BIFROST-*` coverage), live-verified during implementation (#54).
- **Evidence design:** A mocked-unreachable quota-check with a mocked-healthy `/health` response still raises `LLMBudgetUnavailableError` and makes no call; a mocked-empty `budgets` array does the same; a cloud-capable route is refused when MODOK's own local ceiling is exhausted even if Bifrost reports budget available.

## M4C properties (added during M4C — Bounded Iterative Context Retrieval)

### CTRL-PROP-019: Exhausting a context-retrieval bound always fails closed to BLOCKED, never an unbounded expansion or an uncaught exception

- **Behavioral segment:** `run_executing_step`'s `needs_more_context` handling, `resolve_retrieval_request` (`context_compiler.py`), `run_ledger`'s `context_retrieval_count`/`execution_started_at` (M4C)
- **Claim:** For each of the three independent bounds this milestone introduces — retrieval-iteration count (`MAX_CONTEXT_RETRIEVALS`), work-packet context size (`WorkPacketTooLargeError`), and wall-clock execution time (`MAX_EXECUTION_WALLCLOCK_SECONDS`) — reaching or exceeding it produces `StepResult(outcome="blocked", ...)` with a bound-specific reason, never a further retrieval attempt, never an uncaught exception, and never a retrieved reference silently dropped to fit. A requested reference that resolves outside the repository (a path-traversal/escape attempt) is rejected (never read) and still counted against the iteration bound, never granted unlimited free attempts.
- **Quantifiers:** For every `needs_more_context` response, at every value of `context_retrieval_count` from `0` through and past `MAX_CONTEXT_RETRIEVALS`; for every accumulated-reference set, at and past the work-packet token budget; for every run, at and past `MAX_EXECUTION_WALLCLOCK_SECONDS` since `execution_started_at`; for every requested reference, including one that resolves outside the repository root via a symlink or `..` segment.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0015-bounded-iterative-context-retrieval.md`, `docs/llds/ctrl-context-retrieval.md`.
- **Consequence if false:** A worker could loop on `needs_more_context` indefinitely (unbounded inference/time cost), a crafted request could read a file outside the intended repository, or a growing work packet could crash the run instead of failing closed.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Approved, evidence design required before this milestone's implementation is considered done (not deferred).
- **Evidence design:** example-tested against a real `PathEscapeError`-raising request (not merely a mocked rejection), a real `WorkPacketTooLargeError` raised by an actually-oversized accumulated reference set, a real elapsed-time check against a stubbed clock past the wall-clock bound, and a repeated identical request that still increments `context_retrieval_count` rather than looping for free.

## M4G properties (added during M4G — Cognitive Resource Governance)

### CTRL-PROP-020: Assignment-level cumulative budget exhaustion always fails closed to BLOCKED, never bypassed by restart, retry, or a model/backend change

- **Behavioral segment:** `resource_guard` (new), `usage_events`/assignment-budget columns (`run_ledger.py`, M4G)
- **Claim:** Once a run's reconciled cumulative token or cloud-spend usage meets or exceeds its pinned `resource_profile`'s assignment-level budget, no further worker call, repair attempt, or retrieval is dispatched for that run — it transitions to `BLOCKED: budget_exhausted` instead. This holds across a controller restart (the budget check reads persisted `usage_events`, never in-memory state), across a repair attempt vs. a retrieval vs. a plain completion call (all three contribute to the same cumulative total), and across any model/backend substitution for that run.
- **Quantifiers:** For every run, at and past its pinned assignment-level token/cloud budget, across any sequence of restarts, retries, retrievals, and backend calls.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md`.
- **Consequence if false:** An assignment's actual inference/cloud cost could grow without bound across repair attempts, retrievals, and restarts even though each individual M4C-era bound (iterations, size, wall-clock) is separately respected — the specific failure mode this milestone exists to close.
- **Downstream dependencies:** CTRL-PROP-021 (this property is only as strong as the usage data it reads).
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M4G's LLD, before M4G's code.
- **Evidence design:** Required at M4G's LLD. Will need: a real run driven past its configured assignment budget purely through repeated (non-identical) retrieval/repair cycles; a restart injected mid-run confirming the post-restart check still sees the pre-restart cumulative total; a test confirming a retrieval-only run and a repair-only run both contribute to, and can separately exhaust, the same cumulative ceiling.

### CTRL-PROP-021: Missing or unverifiable usage-reconciliation data is treated as budget-exhausted, never as unlimited authorization

- **Behavioral segment:** `reconcile_assignment_usage` (new, M4G)
- **Claim:** If Bifrost's accounting for a run's correlation identifiers cannot be positively confirmed (unreachable, erroring, or returning a result that cannot be attributed to this run with confidence), the run's resource guard treats that run as budget-exhausted for the purposes of authorizing a further call — it never falls back to "usage unknown, so permit." This mirrors CTRL-PROP-018's existing discipline (an empty/unconfirmed budget signal is never read as "unlimited"), extended from the gateway's per-key check to this milestone's new per-assignment check.
- **Quantifiers:** For every reconciliation attempt, for every combination of Bifrost reachable/unreachable/erroring/ambiguous-attribution.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md` (extends `docs/adr/0014`'s CTRL-PROP-018 discipline).
- **Consequence if false:** A Bifrost outage or a correlation-attribution bug would silently convert "budget enforcement is currently broken" into "this assignment has no budget," defeating the entire milestone under exactly the failure condition it's meant to guard against.
- **Downstream dependencies:** CTRL-PROP-020 depends on this.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M4G's LLD.
- **Evidence design:** A mocked-unreachable Bifrost accounting query still yields a fail-closed guard decision; a mocked response with no rows matching this run's correlation identifiers does the same; neither case is distinguishable, from the guard's decision alone, from an actually-exhausted budget.

### CTRL-PROP-022: Usage reconciliation never double-counts the same underlying Bifrost log row across repeated reconciliation calls or restarts

- **Behavioral segment:** `usage_events` table, `reconcile_assignment_usage` (M4G)
- **Claim:** Reconciling the same run's usage twice (whether because the orchestrator re-checks the budget at a later boundary, or because the controller restarted between reconciliations) never increases the recorded cumulative usage beyond what the real, distinct Bifrost log rows for that run actually total.
- **Quantifiers:** For every run, for any number of reconciliation calls, in any order, across any number of restarts.
- **Property class:** Idempotency invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md` (the `UNIQUE` constraint on `usage_events.bifrost_log_id`).
- **Consequence if false:** An assignment could be reported as budget-exhausted (or, worse, under-counted) purely as an artifact of how many times it happened to be reconciled, rather than how much inference it actually consumed — directly violates this milestone's own "does not double count on recovery" acceptance criterion.
- **Downstream dependencies:** CTRL-PROP-020.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M4G's LLD.
- **Evidence design:** Reconcile the same run twice in a row with no new Bifrost activity in between — recorded cumulative usage must be byte-for-byte identical; reconcile, restart, reconcile again — same result; a genuinely new Bifrost log row between two reconciliations increases the total by exactly that row's usage, not by more.

### CTRL-PROP-023: A budget extension, pause, or resume is only ever recorded with a human operator on the allowlist as its authorizing actor

- **Behavioral segment:** Operator control CLI (new, M4G), reusing the ADR-0009 authorization gate
- **Claim:** `budget extend`/`pause`/`resume` never succeeds for a non-human actor (bot, GitHub App, service/controller identity) regardless of allowlist membership — the identical rule CTRL-PROP-005 already establishes for initial run authorization, applied to this new authorizing-event type.
- **Quantifiers:** For every extension/pause/resume attempt, for every actor type.
- **Property class:** Authorization / provenance invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md`, `docs/adr/0009-revision-specific-authorization.md`.
- **Consequence if false:** A budget ceiling — the mechanism this entire milestone exists to make authoritative — could be silently raised by the same kind of non-human actor CTRL-PROP-005 already exists to exclude from initial authorization, defeating the guard without ever touching its accounting logic.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Candidate. Evidence design required at M4G's LLD.
- **Evidence design:** A simulated bot/service-identity extension attempt is rejected identically to how CTRL-PROP-005 already rejects non-human initial authorization; a genuine human-operator extension is recorded with identity, justification, and timestamp and is the only path that changes the enforced ceiling.

## Residual note

These ten properties from M0/M1, plus seven from M2, are the ones each review round specifically asked to be identified. They are not claimed to be exhaustive — a fuller property-discovery pass belongs with each owning LLD as further milestones add code, per standard MAPS/LID integration (MAPS runs "after a LID map or equivalent understanding exists"). The M1 properties were registered ahead of their code and required evidence design at each owning LLD; the M2 properties were registered alongside already-built, already-tested code, several (CTRL-PROP-013 specifically) verified empirically against this machine before implementation even began, precisely because the claim could not safely be assumed true from documentation or precedent alone. Evidence design for every property remains ordinary tests-first LID sequencing, not something deferred to M6 (which concerns only whether a formal LAPS proof is later built for any of these, a separate and higher bar). CTRL-PROP-008 (bounded local inference concurrency) was found, during the M4G review, to have been asserted as structurally enforced when it was not actually wired — a reminder that a property's `Disposition` reflects what was last actually checked against the code, not a permanent guarantee once written.
