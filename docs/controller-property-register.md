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
- **Disposition:** Resolved, **and strengthened** following an independent post-PR-#60 review (finding 1): the originally-shipped check compared *already-consumed* usage against the budget only — a pure post-consumption breaker that could still let one call push usage past the limit before the next check caught it. `check_preflight_limits` now also reserves the next call's worst case (`profile.active_context_token_budget + profile.reserved_output_tokens`) before authorizing dispatch — a genuine pre-consumption ceiling for token budgets. The cloud-budget check remains post-consumption only (no $/token rate exists in this milestone to estimate a worst-case dollar cost in advance) — stated as a real, undisguised limitation, not silently left implicit.
- **Evidence design:** Hermetic: `test_preflight_blocks_before_dispatch_when_next_call_could_exceed_budget`/`test_preflight_allows_when_next_call_worst_case_still_fits` (`CTRL-BUDGET-017`). Live: `test_m4g_gate_real_omlx.py` — a real run's next call was refused using real reconciled usage (957 real tokens) still numerically below its configured budget, because the worst-case reservation would have exceeded it; a restart simulation (fresh `load_usage_totals` call, no in-memory state) confirmed the same real total persisted; two real reconciliation calls in a row produced byte-identical totals (no double-counting).

### CTRL-PROP-021: Missing or unverifiable usage-reconciliation data is treated as budget-exhausted, never as unlimited authorization

- **Behavioral segment:** `reconcile_assignment_usage` (new, M4G)
- **Claim:** If Bifrost's accounting for a run's correlation identifiers cannot be positively confirmed (unreachable, erroring, or returning a result that cannot be attributed to this run with confidence), the run's resource guard treats that run as budget-exhausted for the purposes of authorizing a further call — it never falls back to "usage unknown, so permit." This mirrors CTRL-PROP-018's existing discipline (an empty/unconfirmed budget signal is never read as "unlimited"), extended from the gateway's per-key check to this milestone's new per-assignment check.
- **Quantifiers:** For every reconciliation attempt, for every combination of Bifrost reachable/unreachable/erroring/ambiguous-attribution.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md` (extends `docs/adr/0014`'s CTRL-PROP-018 discipline).
- **Consequence if false:** A Bifrost outage or a correlation-attribution bug would silently convert "budget enforcement is currently broken" into "this assignment has no budget," defeating the entire milestone under exactly the failure condition it's meant to guard against.
- **Downstream dependencies:** CTRL-PROP-020 depends on this.
- **Priority:** High.
- **Disposition:** Resolved, **with a real gap closed** following an independent post-PR-#60 review (finding 2): the originally-shipped reconciliation fell back to recording `cost_usd=0.0` whenever Bifrost's `logs` table lacked a recognized cost column — numerically indistinguishable from a *confirmed* `$0.00`, which is exactly the "unknown silently becomes zero/unlimited" failure this property exists to rule out. Fixed: `UsageTotals`/`usage_events` now carry a `cost_confirmed` flag (`CTRL-RUN-034`), and `check_preflight_limits` fails closed on an unconfirmed cost whenever a cloud budget is actually configured (`CTRL-BUDGET-016`), independent of what numeric placeholder is stored. Also found live (not from documentation): Bifrost's real `logs.id` is a UUID string, not the integer this property's original schema assumed — `usage_events.bifrost_log_id` corrected to `TEXT` before this was ever deployed with real data.
- **Evidence design:** Hermetic: `test_preflight_blocks_when_cost_is_unconfirmed_and_cloud_budget_configured`, `test_preflight_allows_unconfirmed_cost_when_no_cloud_budget_configured`, `test_reconcile_falls_back_to_zero_cost_when_cost_column_absent` (`CTRL-ACCT-007`). Live: `test_m4g_gate_real_omlx.py` confirmed a real Bifrost-routed call recorded `cost_confirmed=True` (the real `logs` table does carry a `cost` column, contrary to this project's own earlier unconfirmed worry) and that pointing reconciliation at a nonexistent `logs.db` path real-time produced `GuardOutcome(allowed=False, reason="...could not be confirmed")`, never a silent zero.

### CTRL-PROP-022: Usage reconciliation never double-counts the same underlying Bifrost log row across repeated reconciliation calls or restarts

- **Behavioral segment:** `usage_events` table, `reconcile_assignment_usage` (M4G)
- **Claim:** Reconciling the same run's usage twice (whether because the orchestrator re-checks the budget at a later boundary, or because the controller restarted between reconciliations) never increases the recorded cumulative usage beyond what the real, distinct Bifrost log rows for that run actually total.
- **Quantifiers:** For every run, for any number of reconciliation calls, in any order, across any number of restarts.
- **Property class:** Idempotency invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md` (the `UNIQUE` constraint on `usage_events.bifrost_log_id`).
- **Consequence if false:** An assignment could be reported as budget-exhausted (or, worse, under-counted) purely as an artifact of how many times it happened to be reconciled, rather than how much inference it actually consumed — directly violates this milestone's own "does not double count on recovery" acceptance criterion.
- **Downstream dependencies:** CTRL-PROP-020.
- **Priority:** High.
- **Disposition:** Resolved. **Real finding, not a violation of this property but adjacent to it:** live verification found an actual write-visibility lag (observed up to ~5-6s on this laptop) between a Bifrost call returning and its log row becoming queryable — a genuinely-absent row and a momentarily-delayed one read identically (zero matching rows) on a single query. This property (no double-counting) is unaffected and holds as specified; a *separate*, explicitly recorded limitation is that a preflight check running immediately after a call, within that same lag window, could transiently under-count that call's own usage. Documented in `docs/llds/ctrl-resource-guard.md` Deferred section, not silently absorbed into this property's own claim.
- **Evidence design:** Hermetic: `test_reconcile_twice_with_no_new_rows_does_not_double_count`, `test_reconcile_survives_simulated_restart`, `test_reconcile_increases_by_exactly_the_new_rows_amount`. Live: `test_m4g_gate_real_omlx.py` reconciled the same real run twice in a row (byte-identical `UsageTotals`) and again after a simulated restart (fresh `load_usage_totals` call) — real confirmation, not only a fake `logs.db`.

### CTRL-PROP-023: A budget extension, pause, or resume is only ever recorded with a human operator on the allowlist as its authorizing actor

- **Behavioral segment:** Operator control CLI (new, M4G), reusing the ADR-0009 authorization gate
- **Claim:** `budget extend`/`pause`/`resume` never succeeds for a non-human actor (bot, GitHub App, service/controller identity) regardless of allowlist membership — the identical rule CTRL-PROP-005 already establishes for initial run authorization, applied to this new authorizing-event type.
- **Quantifiers:** For every extension/pause/resume attempt, for every actor type.
- **Property class:** Authorization / provenance invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md`, `docs/adr/0009-revision-specific-authorization.md`.
- **Consequence if false:** A budget ceiling — the mechanism this entire milestone exists to make authoritative — could be silently raised by the same kind of non-human actor CTRL-PROP-005 already exists to exclude from initial authorization, defeating the guard without ever touching its accounting logic.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Resolved, **with an explicit trust-boundary precision added** following an independent post-PR-#60 review (finding 3): this property's evidence shows the CLI rejects a non-approved login name, which is necessary but was at risk of being read as more than it is. Stated precisely now: `_authorize_operator` checks that `--operator <login>` names an approved allowlist entry — it is **not cryptographic authentication** of the process invoking the CLI. The actual security boundary is OS-level access to run `modok-controller` at all on the machine holding `policy.toml`/`run_state.db`, identical to this CLI's `benchmark` command and every other controller entry point — not a weaker boundary specific to budget commands. Separately, verified structurally (not only documented) that a worker's response has no code path into these commands at all: `execution.py`/`patch_proposal.py`/`worker_adapter.py`/`context_compiler.py` never import `modok_controller.cli`, and `cli.py` contains no `eval`/`exec` a model-controlled string could reach — extending `CTRL-PROP-016`'s existing closed-dispatch guarantee to this module.
- **Evidence design:** `test_authorize_operator_is_a_name_check_not_authentication` (demonstrates the name-check-only behavior explicitly, not just by omission); `test_operator_cli_is_never_imported_by_any_worker_facing_module` (`CTRL-BUDGET-019`, grep/AST-based structural check, mirroring `CTRL-PROP-016`'s own method). A simulated bot/service-identity extension attempt is rejected identically to how `CTRL-PROP-005` already rejects non-human initial authorization; a genuine human-operator extension is recorded with identity, justification, and timestamp and is the only path that changes the enforced ceiling.

### CTRL-PROP-024: A budget extension never authorizes resuming a different BLOCKED event than the one it was recorded for, and the CLI's mutating commands never partially mutate state on a rejected repeat

- **Behavioral segment:** `resume_from_budget_extension`, `record_budget_extension` (`run_ledger.py`); `budget extend`/`pause`/`resume` (`cli.py`) — added following an independent post-PR-#60 review (finding 4)
- **Claim:** (a) A `budget_extensions` row authorizes resumption only of the specific `BLOCKED` transition it was recorded against (`authorizes_block_rowid`, anchored to `run_transitions.rowid` — not a timestamp, which can collide within the same wall-clock second); a stale row from a prior, already-resolved block never authorizes a later, unrelated one. (b) `budget extend`/`pause`/`resume` check the run's current state **before** performing any write; a rejected repeat (e.g. re-running `budget extend` on an already-resumed run) mutates nothing — no new audit row, no changed budget ceiling, no changed `blocked_reason`.
- **Quantifiers:** For every run with more than one `BLOCKED` incident over its lifetime; for every repeated/interrupted CLI invocation.
- **Property class:** Authorization / provenance invariant; idempotency invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md` (finding-4 addendum), `docs/llds/ctrl-resource-guard.md`.
- **Consequence if false:** (a) An old, unrelated authorization could silently resume a run blocked for a completely different, never-reviewed reason. (b) A mistaken or repeated operator command could silently inflate a budget ceiling (or corrupt `blocked_reason`, via the pre-existing `block_run` ordering) even when its actual intended effect (resuming/pausing) is rejected.
- **Downstream dependencies:** CTRL-PROP-023.
- **Priority:** High.
- **Disposition:** Resolved. `CTRL-RUN-035` (staleness), `CTRL-BUDGET-021`/`022` (upfront state check, interrupted-operation safety).
- **Evidence design:** `test_stale_budget_extension_does_not_authorize_a_later_unrelated_block`, `test_fresh_budget_extension_after_a_second_block_does_authorize_resumption`, `test_fresh_budget_extension_check_is_immune_to_same_second_timestamp_collisions` (`run_ledger.py`); `test_repeated_budget_extend_on_already_executing_run_mutates_nothing`, `test_pause_on_already_blocked_run_mutates_nothing`, `test_interrupted_extension_is_safely_resumable_by_retrying` (`cli.py`).

### CTRL-PROP-025: The assignment-token ceiling holds across consecutive dispatches even when prior usage is not yet visible to reconciliation

- **Behavioral segment:** `resource_guard.check_preflight_limits`, `run_ledger.reserve_pending_usage`/`clear_pending_reservation`/`count_usage_events`, `execution.run_executing_step` — added after live verification (not hermetic review alone) found a genuine gap
- **Claim:** A dispatch whose own usage has not yet become visible via reconciliation (a real, measured Bifrost write-visibility lag of up to ~5-6s on this deployment) is still counted against the assignment token budget for the purposes of authorizing the *next* dispatch on that run — via a persisted reservation, set before dispatch and cleared only once a new `usage_events` row lands or a generous timeout elapses. This property is *additional* to CTRL-PROP-020's existing claim, not a restatement of it: CTRL-PROP-020 is about cumulative exhaustion eventually being detected; this property is specifically about the *window* during which usage is dispatched-but-unconfirmed, which an earlier version of `check_preflight_limits` read as zero.
- **Quantifiers:** For every run with an assignment token budget configured, across any sequence of dispatches whose Bifrost log rows become visible with any delay up to and including `RESERVATION_TIMEOUT_SECONDS`.
- **Property class:** Safety / fail-closed invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md`'s second addendum, `docs/llds/ctrl-resource-guard.md`.
- **Consequence if false:** A run could dispatch more real inference calls than its budget permits, each one checked while the previous one's real cost was still invisible to reconciliation — the exact failure mode an operator asked this review to specifically test for, found real via live verification, not hypothetical.
- **Downstream dependencies:** CTRL-PROP-020, CTRL-PROP-021.
- **Priority:** High.
- **Disposition:** Resolved, confirmed by live verification against real Bifrost, not only hermetic mocks. The fix is deliberately minimal: persistent controller state (three new `runs` columns) and the existing correlation between "this run is EXECUTING, therefore at most one attempt is ever in flight" — no new accounting service, no new external dependency.
- **Evidence design:** Hermetic: `test_preflight_blocks_second_dispatch_while_first_reservation_is_still_outstanding`, `test_preflight_clears_reservation_once_a_new_usage_event_lands`, `test_preflight_clears_reservation_after_timeout_when_never_confirmed`, `test_reserve_pending_usage_accumulates_rather_than_overwrites`, `test_pending_reservation_persists_across_a_simulated_restart`. Live: `test_m4g_gate_real_omlx.py` — a real dispatch's reservation (10,000 tokens) was confirmed present immediately after a real call; reconciliation immediately afterward showed `0` real tokens (the lag, observed again); a follow-up preflight check against a budget of `2 * worst_case - 1` (chosen so neither the reconciled total+worst-case-alone nor the reservation alone would trip it) was refused — isolating and proving the reservation's real, necessary contribution, not a coincidental block from an already-existing check.

### CTRL-PROP-026: A budget extension's final state transition cannot be won by two concurrent callers

- **Behavioral segment:** `run_ledger.transition` (new `expected_from_state` compare-and-swap), `resume_from_budget_extension` — added following an independent review's explicit request to verify this "not merely [via] a preliminary state check"
- **Claim:** Two callers that both read a run's state as `BLOCKED` before either writes (a genuine race between two CLI processes, or any other future caller) cannot both successfully transition it to `EXECUTING` — the mutation is an atomic `UPDATE ... WHERE run_id = ? AND state = ?`, so only the first to commit succeeds; the second's `WHERE` clause no longer matches and it raises `InvalidTransitionError`, never silently double-applying. `_connect`'s new `PRAGMA busy_timeout` ensures the losing caller sees this as a clean exception rather than a raw `sqlite3.OperationalError` from lock contention.
- **Quantifiers:** For every pair of concurrent `resume_from_budget_extension` (or any future `expected_from_state`-using) calls against the same `run_id`.
- **Property class:** Idempotency / concurrency-safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0016-cognitive-resource-governance.md`'s second addendum.
- **Consequence if false:** Two concurrent operator actions (or a retry racing a still-in-flight first attempt) could both "succeed," double-recording a resumption and potentially double-triggering whatever follows a successful resume.
- **Downstream dependencies:** CTRL-PROP-024.
- **Priority:** Medium — the realistic trigger (two CLI processes racing the same `run_id` within the same sub-second window) is rare for a human-operated command, but the fix is small and directly answers what the review asked to verify.
- **Disposition:** Resolved. The preceding precondition reads (`blocked_reason`, `budget_extensions` freshness) remain ordinary reads and can be stale by the time the atomic transition runs — deliberately acceptable, because the final compare-and-swap is what actually matters and is race-safe regardless of how stale those reads were. `record_budget_extension`/`update_assignment_budget` are not made atomic with the transition (both remain idempotent-safe to repeat: a harmless duplicate audit row, a last-write-wins budget value) — a known, accepted, low-probability-impact residual, not hidden.
- **Evidence design:** `test_resume_from_budget_extension_is_race_safe_under_concurrent_invocation`, `test_transition_with_expected_from_state_raises_when_state_already_moved`, `test_transition_with_expected_from_state_succeeds_when_state_matches`, `test_transition_without_expected_from_state_behaves_exactly_as_before` (confirming the other 15+ existing `transition()` callers are unaffected).

## M4F properties (added during M4F — Evidence-Driven OODA Execution)

### CTRL-PROP-027: A decision record always names the specific uncertainty, acceptance criterion, or file it targets

- **Behavioral segment:** New decision/outcome activity table (M4F.1), consulted from `execution.py`'s existing dispatch/retry logic
- **Claim:** No decision record is ever created with a generic or absent justification — each one names the specific target (an acceptance criterion, a file, or a prior `evidence_beyond_compiled_context` reference) the action is meant to address. This is a precondition for CTRL-PROP-028's relevance-checked classification, not decorative metadata.
- **Quantifiers:** For every dispatch decision recorded by M4F's new logic, across every run.
- **Property class:** Provenance / decision-traceability invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md`.
- **Consequence if false:** Outcome classification degrades to a blanket pass/fail signal, reintroducing exactly the overinterpretation risk CTRL-PROP-028 exists to prevent.
- **Downstream dependencies:** CTRL-PROP-028.
- **Priority:** High.
- **Disposition:** Resolved. Implemented and hermetically tested (`controller/src/modok_controller/run_ledger.py`'s `record_ooda_decision` requires `target_kind`/`target_ref` as mandatory keyword arguments with no default).
- **Evidence design:** example-tested against a real decision-record write missing a target (rejected at construction, not silently accepted with a null/empty field) — `controller/tests/test_ooda_decisions.py`.

### CTRL-PROP-028: Outcome classification never asserts an unverified root-cause conclusion, and only classifies against verification evidence relevant to the targeted criterion

- **Behavioral segment:** Outcome classification (M4F.1/M4F.2) — `evidence_beyond_compiled_context` / `verification_failed_within_compiled_context` / `target_criterion_verified` / `target_criterion_unresolved` / `repeated_unproductive`
- **Claim:** A traceback referencing a file outside the current work packet's *compiled context* is classified only as `evidence_beyond_compiled_context` — evidence that further investigation may be useful, and nothing more. This label states only that the reference was absent from what happened to be compiled into this attempt's packet; it is never a claim about the run's *authorized investigation scope* (CTRL-PROP-029 governs that, separately, at the moment retrieval is attempted), and never a claim that the original basis was wrong or that the referenced file contains the root cause. `target_criterion_verified` is asserted only when the *specific* test tied to the decision's named target (identified by node ID from the existing, unnarrowed verification run) is confirmed to have flipped from failing to passing — never from a blanket "the suite exited 0" signal, which could pass for reasons unrelated to the targeted criterion.
- **Quantifiers:** For every outcome classification produced by M4F's logic, across every combination of traceback content and verification result.
- **Property class:** Epistemic-qualification / correctness invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` (operator refinement 1 and refinement 7's relevance requirement).
- **Consequence if false:** MODOK could report verified progress on a hypothesis a passing test never actually exercised, or treat a plausible-looking traceback reference as a confirmed diagnosis — exactly the overinterpretation the operator flagged as the central risk of this milestone.
- **Downstream dependencies:** CTRL-PROP-027, CTRL-PROP-032.
- **Priority:** High.
- **Disposition:** Resolved. Implemented and hermetically tested (`execution.py`'s `handle_verification_failure_reorientation`/`record_target_criterion_outcome`).
- **Evidence design:** example-tested against a fixture where the full suite passes but the specific targeted test was never run/selected (must not classify `target_criterion_verified`); against a fixture where an implicated file is retrieved but the next attempt still fails (must classify `verification_failed_within_compiled_context` or `target_criterion_unresolved`, never a confirmation) — `controller/tests/test_reorientation.py`.

### CTRL-PROP-029: Evidence retrieved via traceback-triggered re-orientation never expands a run's writable paths or authorized permissions, and an authorization rejection is always distinguishable from missing, duplicate, or irrelevant evidence

- **Behavioral segment:** Contradiction-triggered re-orientation (M4F.2), `resolve_retrieval_request`/path-containment (reused from M4C, CTRL-PROP-012)
- **Claim:** A file path extracted from a pytest traceback is resolved exclusively through the existing `read_file` capability and the existing path-containment check — it is never used to directly mutate `allowed_paths`, never passed to a shell, and never `eval`'d. **Revised per independent review (round 2):** a `rejected` resolution (outside the run's authorized worktree boundary) is recorded as its own classification, `evidence_outside_authorized_scope` — never folded into the same bucket as `unresolved` (doesn't exist) or `duplicate` (already known). This is the durable, queryable "request clarification" ADR-0017 Decision 4 calls for; it does not itself force a `BLOCKED` transition — empirically, a real defect's traceback frequently and legitimately passes through third-party/stdlib code, which is outside any worktree's authorization without being evidence of anything wrong, and hard-blocking on every occurrence was rejected as disproportionate. The run proceeds with its ordinary, unchanged-context retry; if the pattern itself recurs, the existing `repeated_unproductive` backstop (CTRL-PROP-034) already applies, no second escalation mechanism is added.
- **Quantifiers:** For every traceback-derived candidate reference, including a crafted/adversarial traceback attempting a path escape, and including the common, non-adversarial case of a traceback frame in third-party/stdlib code.
- **Property class:** Safety / authorization-boundary invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` (operator refinement 2); extends CTRL-PROP-012.
- **Consequence if false:** A crafted test-failure message could be used to read, or worse write to, a path outside the run's authorized scope — turning an evidence-gathering mechanism into a privilege-escalation surface.
- **Downstream dependencies:** CTRL-PROP-012.
- **Priority:** High.
- **Disposition:** Resolved. Implemented and hermetically tested, both at the unit level (`test_reorientation.py`) and the real orchestrator integration level (`test_orchestrator_reorientation.py`'s `test_verifying_failure_outside_authorized_scope_blocks`, confirming a real `BLOCKED` transition with `"evidence_outside_authorized_scope"` in `blocked_reason`). `execution.py:257` computes `allowed_paths` once, from the originally compiled context only, *before* `_load_accumulated_references`/`_with_extra_references` (`execution.py:264-274`) ever append a retrieved reference to `packing_context.references`; `allowed_paths` flows unchanged into `apply_patch_fn(handle.path, proposal.diff, packet.allowed_paths)` (`execution.py:337`), the write-authorization boundary this mechanism never touches.
- **Evidence design:** example-tested against a real `PathEscapeError`-raising traceback-derived reference (mirroring CTRL-PROP-012's own symlink-escape test); against a traceback frame in third-party/stdlib code, confirmed classified `evidence_outside_authorized_scope` without a `BLOCKED` transition at the unit level, and confirmed WITH a real `BLOCKED` transition at the orchestrator level (the unit-level "no transition" check and the orchestrator-level "does transition" check are deliberately different layers — `handle_verification_failure_reorientation` returns the outcome, `orchestrator.py`'s caller is what actually blocks); and against `allowed_paths` itself, asserted unchanged before and after a successful re-orientation retrieval.

### CTRL-PROP-030: Decision/outcome records are idempotently inserted, keyed to a stable per-attempt identity, under the same transactional and replay-safety discipline as existing run-ledger tables

- **Behavioral segment:** `ooda_decisions` table (M4F.1), migration code
- **Claim:** **Revised per independent review (round 2): atomic row insertion alone does not establish idempotent execution — a stable identity and a shared transaction boundary are both required, and are reused from existing mechanisms rather than invented.** Each `ooda_decisions` row carries `run_retry_count`/`run_context_retrieval_count`, read from the run's own two existing counters at the start of the decision-recording function, before either advances further this cycle — a natural, already-existing identity, under `UNIQUE (run_id, run_retry_count, run_context_retrieval_count)` with `INSERT OR IGNORE`, the exact mechanism `usage_events.bifrost_log_id UNIQUE` already establishes. When a retrieval is warranted, the `context_retrievals` insert, the `context_retrieval_count` increment, and the `ooda_decisions` insert commit as **one** SQLite transaction — not three independently-committing statements — so no crash window can advance the counter without a corresponding row, or record a row without the counter reflecting it.
- **Quantifiers:** For every `ooda_decisions` row, across every crash point: before the transaction begins, mid-transaction, and after it commits but before the resulting state transition commits.
- **Property class:** Idempotency / replay-safety invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` Addendum 2, `docs/llds/ctrl-ooda-decision.md`; extends CTRL-PROP-001/020-022's pattern and reuses `usage_events`'s own idempotent-insert mechanism directly.
- **Consequence if false:** A crash-replay could duplicate a decision row, advance a counter without a corresponding record, or — the gap round 1's framing missed — record a row without the counter that would make the *next* crash-replay correctly distinguishable from this one.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Resolved. Implemented and hermetically tested, including a further refinement found while testing: the identity key needed a *third* component, `transitions_count_at_recording` (a count snapshot, not a timestamp — the same pattern M4G's own pending-reservation mechanism already established), since `(run_retry_count, run_context_retrieval_count)` alone collided whenever two genuinely different decisions shared both values (e.g. two consecutive no-retrieval decisions) — see `docs/adr/0017`'s Addendum 3. Orchestrator-level crash-resume (CTRL-DECIDE-034's own fix, `pending_reorientation_resume`) confirmed end-to-end in `test_orchestrator_reorientation.py`'s `test_crash_between_reorientation_commit_and_retry_wait_resumes_without_reverifying` — a simulated crash (state rewound to `VERIFYING`, the one intervening `run_transitions` row removed) resumes directly, never re-verifying, never recording a second decision, never double-incrementing `retry_count`.
- **Evidence design:** example-tested against a crash before the transaction begins, a crash mid-transaction, a crash after commit but before the state transition, and a direct duplicate-insert attempt at an already-recorded identity (`controller/tests/test_ooda_decisions.py`); orchestrator-level crash-resume confirmed in `controller/tests/test_orchestrator_reorientation.py`.

### CTRL-PROP-031: No outcome classification or action selection accepts a model-reported confidence score as evidence

- **Behavioral segment:** Outcome classification, re-orientation selection (M4F.1/M4F.2)
- **Claim:** Every classification and every re-orientation decision is derived solely from deterministic signals already available to the controller (traceback file-path extraction, test node-ID pass/fail identity, retrieval outcome enum, repeat-count) — never from a worker's self-reported certainty, confidence, or probability field, even if such a field exists in a worker's structured response.
- **Quantifiers:** For every classification/selection this milestone's logic performs.
- **Property class:** Correctness / evidence-integrity invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md`; the M4F audit's explicit instruction "do not assume that model-generated confidence scores constitute reliable evidence of progress."
- **Consequence if false:** A worker's miscalibrated or manipulable self-report could silently steer MODOK's next action, defeating the deterministic-first discipline this entire plane is built on.
- **Downstream dependencies:** CTRL-PROP-028.
- **Priority:** Medium.
- **Disposition:** Resolved. `failure_analysis.py`/`execution.py`'s classification functions take only `junit_report`/`verification_stdout`/the parsed `FailureLocation` as input — structurally, no `PatchProposal` confidence-shaped field is ever read by any of them (`PatchProposal` itself only carries `base_revision`/`completion_status`/`diff`/`requested_path`/`explanation` — `patch_proposal.py`).
- **Evidence design:** structural review (the classification call graph in `execution.py`/`failure_analysis.py` takes no `PatchProposal`/worker-response object as an argument at all, mirroring CTRL-PROP-016's grep/AST method by construction rather than by a separate grep pass).

### CTRL-PROP-032: The specific test tied to a decision's target is *positively* confirmed passing, reflects only the winning attempt's own verification basis, and the existing verification command set is never narrowed to accommodate it

- **Behavioral segment:** `run_verifying_step`'s `pytest --junitxml=...` invocation (additive flag only, unchanged scope); `parse_junit_outcome` (new, `docs/llds/ctrl-ooda-decision.md`); `verification_basis_modified` flag
- **Claim:** A `target_criterion_verified` classification requires (a) `parse_junit_outcome` to return `"passed"` for the target's own node ID from *this attempt's* `--junitxml` report — **never inferred from the target's absence from the failure list**, which the independent review correctly identified as insufficient: empirically, a whole file's collection failure can abort the entire pytest session (reproduced directly: `!!!! Interrupted: 1 error during collection !!!!`, suppressing *every* test's result, not only the broken file's), making "absent from failures" indistinguishable from "never ran at all." `parse_junit_outcome`'s `"absent"`/`"skipped"`/`"error"` outcomes are each distinct from `"passed"` and none of them satisfies this classification. And (b) the winning patch's own diff must not touch the targeted test's own file, nor a recognized pytest-configuration file — **confirmed sufficient to check only the current attempt's diff, not a history of prior attempts, by verifying directly against the worktree/context-compilation code**: `worktree.py`'s `reset_worktree` performs `git reset --hard <base_sha>` + `git clean -fd` unconditionally at the start of every `EXECUTING` attempt, and context compilation/retrieval reads only from the separate, never-mutated shared checkout (`repo_path`) — a prior attempt's test/config modification cannot mechanically reach the winning attempt's worktree or its retrieved context, so checking only the current diff is structurally sufficient, not merely an assumption about "the last patch probably matters most."
- **Quantifiers:** For every `target_criterion_verified` classification, across every `parse_junit_outcome` value × every (targeted test/config file touched by the winning diff or not) combination, and across any number of prior attempts that may have themselves touched the test/config.
- **Property class:** Verification-integrity invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` (operator refinement 7; extended per independent review rounds 1 and 2), `docs/llds/ctrl-ooda-decision.md`.
- **Consequence if false:** MODOK could report verified engineering progress on a test that was never actually collected, on a change that silently broke something a narrowed check set no longer covered, on a patch that manufactured a pass by weakening the check meant to catch the defect, or — the round-2 concern — on a weakening introduced by an *earlier* attempt that the winning attempt's own diff never re-introduces but that the checker wrongly still credits or blames.
- **Downstream dependencies:** CTRL-PROP-028.
- **Priority:** High.
- **Disposition:** Resolved. Implemented and hermetically tested end to end: `run_verifying_step` adds `--junitxml=...` purely additively (`capabilities/runners.py`'s `run_approved_command` gained an `extra_args` parameter for exactly this, appended to, never replacing, the statically-approved base command); `record_target_criterion_outcome` positively confirms via `parse_junit_outcome` and checks `verification_basis_modified` via the winning diff's own touched-paths.
- **Evidence design:** example-tested against each non-`"passed"` `parse_junit_outcome` value including `"absent"`; against a fixture confirming `--junitxml` is purely additive (`controller/tests/test_sandbox.py`'s `test_approved_command_extra_args_appends_without_replacing_base`); against the winning diff touching the targeted test's own file or a recognized pytest-config file (`controller/tests/test_reorientation.py`).

### CTRL-PROP-033: A Quine-surfaced match is evidence warranting investigation, never proof of an identical root cause, wherever future decision logic consumes it

- **Behavioral segment:** `SimilarityMatch.review_status`, `actionable-issue-pattern` standing query (diagnostic plane, pre-existing) — this property states how any future OODA-era decision logic must treat their output, not a change to the diagnostic plane itself
- **Claim:** A `KnownIssue`/`Fix` match surfaced via the existing `actionable-issue-pattern` standing query, or a `SimilarityMatch` node's `candidate`/`confirmed` `review_status`, is treated by any controller-side decision logic as evidence that a prior fix may be relevant — never as license to skip verification, reuse the prior fix's diff unverified, or assert the current issue's root cause is identical without independent confirmation.
- **Quantifiers:** For every controller-side consumption of a diagnostic-plane similarity/recurrence signal, present or future.
- **Property class:** Epistemic-qualification invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` (operator refinement 5); restates the diagnostic plane's own existing `candidate`/`confirmed` semantics (`docs/high-level-design.md` Key Design Decision #4) as a constraint on this plane's future consumption of them. **Epistemic consistency confirmed at the LLD phase (independent-review finding 3):** this property applies without exception to *every* diagnostic-plane recurrence signal, including an exact error-signature match to an already-fixed `KnownIssue` that the standing query's own documentation describes as its strongest case — that documentation describes the detection signal's pre-existing strength, not this plane's epistemic license to treat it as proof. `docs/adr/0017`'s Addendum corrects a Context-section quotation that read otherwise without this qualification.
- **Consequence if false:** A future OODA decision step could shortcut real verification on the strength of a superficial signature match, reintroducing exactly the overinterpretation risk this milestone's outcome-classification properties (CTRL-PROP-028) exist to prevent, at the cross-issue rather than within-run level.
- **Downstream dependencies:** none (no controller-side consumer exists yet — this property constrains the one this ADR deliberately does not build, M4F.4, should a future milestone revisit it).
- **Priority:** Medium.
- **Disposition:** Approved. No evidence design yet — no code path exists to test; revisit when a future milestone builds a controller-side consumer of this signal.

### CTRL-PROP-034: `repeated_unproductive` distinguishes genuine stagnation from retrieval-free deterministic progress, and remains an observability classification only, never a second enforcement mechanism

- **Behavioral segment:** `ooda_decisions` classification logic (M4F.2), `verification_fingerprint` (added per independent review, round 2), reusing `profile.max_repeated_identical_retrievals` (M4G)
- **Claim:** A `repeated_unproductive` classification requires **three** conditions against the immediately preceding `ooda_decisions` row for the same run: identical `target_ref`, `incorporated_retrieval_id IS NULL` on both, **and identical `verification_fingerprint`** (a deterministic hash over the failing node-ID set and deepest-frame location for that attempt). **Revised per independent review:** the first two conditions alone, as round 1 specified them, would have misclassified genuine progress as stagnation whenever a deterministic observation — an eliminated failure, a different exception, a shifted failure line — occurred without any new file being retrieved; a changed fingerprint now always resets the trailing-run count to zero, even with zero retrieval activity between attempts. Never itself calls `block_run`, raises, or mutates `state`; enforcement of the underlying bound remains exclusively `check_retrieval_limits`'/`check_preflight_limits`' existing job, unchanged and undiverged.
- **Quantifiers:** For every `ooda_decisions` row classified or eligible to be classified `repeated_unproductive`, across every combination of (same/different target) × (retrieval occurred or not) × (fingerprint changed or not).
- **Property class:** Correctness / non-duplication-of-enforcement invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` Addendum 2, `docs/llds/ctrl-ooda-decision.md` (operator refinements "reuse existing M4C/M4G counters and circuit breakers" and "distinguish absence of newly retrieved context from absence of new engineering evidence").
- **Consequence if false:** Either a second, parallel enforcement path diverging from M4C/M4G's existing circuit breakers (the round-1 concern, still guarded against), or — the round-2 concern — MODOK's own ledger mischaracterizing genuine, retrieval-free engineering movement as unproductive repetition, which could mislead a human reviewer or M4F.3's benchmark into undercounting real progress.
- **Downstream dependencies:** CTRL-PROP-019 (M4C's existing repeated-identical-retrieval bound), CTRL-PROP-028.
- **Priority:** Medium.
- **Disposition:** Resolved. Implemented and hermetically tested (`execution.py`'s `_repeated_unproductive_run_length`).
- **Evidence design:** example-tested confirming a `repeated_unproductive` write leaves `state` unchanged; confirming a row with new evidence resets the count; confirming the threshold equals `profile.max_repeated_identical_retrievals` with no separate field; and confirming a sequence of same-target, no-retrieval attempts whose failing-test set shrinks each time never advances the trailing count past zero — `controller/tests/test_reorientation.py`'s `test_reorientation_repeated_unproductive_after_threshold_with_unchanged_fingerprint`/`test_reorientation_changed_fingerprint_resets_repeated_unproductive_without_retrieval`.

### CTRL-PROP-035: The next worker attempt demonstrably incorporates newly retrieved evidence, verified at the rendered-prompt level

- **Behavioral segment:** `_load_accumulated_references`/`_with_extra_references` (M4C, reused unchanged), `worker_adapter.build_worker_messages`
- **Claim:** Following a re-orientation retrieval (`evidence_beyond_compiled_context`), the *next* `EXECUTING` attempt's rendered worker prompt contains the retrieved reference's excerpt — not merely a `context_retrievals`/`ooda_decisions` row recording that a retrieval occurred. Ledger bookkeeping alone does not prove incorporation; only the text actually sent to the worker does.
- **Quantifiers:** For every re-orientation retrieval followed by a resumed `EXECUTING` attempt.
- **Property class:** Correctness / verification invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` Addendum, `docs/llds/ctrl-ooda-decision.md` (operator investigation item "how the next worker attempt demonstrably incorporates newly acquired evidence").
- **Consequence if false:** MODOK could record a correct-looking retrieval that never actually reaches the worker — the mechanism would *appear* adaptive in the ledger while the worker silently repeats its previous attempt with no new information.
- **Downstream dependencies:** none.
- **Priority:** High.
- **Disposition:** Resolved at the hermetic level this session (the `packing_context.references` check); the live, rendered-prompt confirmation against a real fixture remains deferred to live verification, per this milestone's own phase gate.
- **Evidence design:** hermetic, asserting the retrieved reference appears in `packing_context.references` for the next attempt — `controller/tests/test_orchestrator_reorientation.py`'s `test_verifying_failure_with_new_evidence_resumes_via_retry_wait` confirms this end-to-end through the real orchestrator (the retrieved reference is present, `context_retrieval_count` increments, the decision row records `incorporated_retrieval_id`). Live: asserting the retrieved file's excerpt literally appears in `build_worker_messages`'s rendered output for a real resumed attempt against a real fixture — not yet performed, deferred to live verification.

### CTRL-PROP-036: The three-arm benchmark compares credible, equivalently-scored, pinned conditions, with a corpus fixed before M4F.2's behavior exists and every result — favorable or not — reported

- **Behavioral segment:** M4F.0/M4F.3 benchmark harness (`docs/llds/ctrl-ooda-benchmark.md`)
- **Claim:** (a) Arm A (ordinary exploration) receives the same objective/acceptance-criteria/verification-command information as Arms B/C and the full worktree as its writable scope — never a pre-filtered or otherwise handicapped comparator; (b) all three arms are scored by the identical `parse_junit_outcome`-based verified-completion check and the identical `usage_events`-based token accounting; (c) base revision, resource profile, and model-invocation parameters are asserted equal across all three arms before any is dispatched, never merely assumed comparable; (d) the benchmark corpus (item identities, count, composition) is fixed, recorded, and content-hash-verified unchanged between its creation at M4F.0 and its use at M4F.3 — never adapted after M4F.2's behavior is known; (e) the corpus includes both controlled fixtures and at least one real engineering ticket from an already fixture-gate-passed enrolled project; (f) the harness's report includes every corpus item's result for every arm, including one where Arm A matches or outperforms Arm C, with inconclusive defect classes reported as such rather than rounded into a direction.
- **Quantifiers:** For every benchmark run, across every corpus item and every arm.
- **Property class:** Correctness / methodological-validity invariant.
- **Authority:** SPECIFIED — basis: `docs/adr/0017-evidence-driven-ooda-execution.md` Addendum 2 (independent-review finding "benchmark validity"), `docs/llds/ctrl-ooda-benchmark.md`.
- **Consequence if false:** The benchmark could appear to demonstrate MODOK's value while actually measuring an artificially handicapped comparator, an uncontrolled set of conditions, a corpus tuned in hindsight, or a report that silently omits unfavorable results — undermining the very "does MODOK provide measurable value" claim this milestone exists to substantiate honestly.
- **Downstream dependencies:** CTRL-PROP-028 (the same positive-verification machinery the benchmark reuses for scoring).
- **Priority:** Medium.
- **Disposition:** Approved, partially evidenced this session, most of the claim still pending the full benchmark harness. Only the shared scoring function (claim (b), the "identical verified-completion check across arms" half) is implemented and tested (`benchmark_ooda.py`'s `score_verified_completion`). Claims (a), (c), (d), (e), (f) — Arm A's credible construction, pinned-condition assertions, corpus sequencing/composition, and honest reporting — are not yet built: Arm A's own packet construction surfaced a real, unresolved design question (no existing wildcard/whole-repo `allowed_paths` sentinel; inventing one touches CTRL-PROP-012's authorization-critical check) recorded in `docs/adr/0017`'s Addendum 3 rather than worked around, and the full three-arm corpus run requires a real or realistically-faked worker, deferred to live verification per this milestone's own phase gate.
- **Evidence design:** `score_verified_completion` example-tested against positive/absent/skipped/malformed junit outcomes (`controller/tests/test_benchmark_ooda.py`). The remaining evidence design (`CTRL-BENCH-001`/`002`/`009`/`011`–`014`) is unchanged from the LLD and still pending implementation.

## Residual note

These ten properties from M0/M1, plus seven from M2, are the ones each review round specifically asked to be identified. They are not claimed to be exhaustive — a fuller property-discovery pass belongs with each owning LLD as further milestones add code, per standard MAPS/LID integration (MAPS runs "after a LID map or equivalent understanding exists"). The M1 properties were registered ahead of their code and required evidence design at each owning LLD; the M2 properties were registered alongside already-built, already-tested code, several (CTRL-PROP-013 specifically) verified empirically against this machine before implementation even began, precisely because the claim could not safely be assumed true from documentation or precedent alone. Evidence design for every property remains ordinary tests-first LID sequencing, not something deferred to M6 (which concerns only whether a formal LAPS proof is later built for any of these, a separate and higher bar). CTRL-PROP-008 (bounded local inference concurrency) was found, during the M4G review, to have been asserted as structurally enforced when it was not actually wired — a reminder that a property's `Disposition` reflects what was last actually checked against the code, not a permanent guarantee once written.
