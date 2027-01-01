# MODOK: From diagnostic memory to an agentic engineering controller

Proposed implementation roadmap for the Ai exocortex | 30 December 2026

> **M0 architecture review — three rounds completed 2026-12-30; gate CLOSED.** Round 1 decided execution-plane placement, task-store choice, and service boundary (`docs/adr/0001`–`0007`). Round 2 found and closed real gaps in that first pass — event-journal durability, GitHub publication exactly-once semantics, authorization granularity, the pointer-first/work-packet distinction, cross-plane resource contention, and an overstated M0.3 completion claim (`docs/adr/0008`–`0011`). Round 3 finalized the three judgment calls round 2 had left open (mid-flight revocation, self-authorization, material-content-change handling) and specified the remaining mechanical details (journal retention/gap-recovery, uncertain-publication handling). This document is retained as the milestone roadmap (M1 onward); §4 and §7 below match the three-times-reviewed architecture. **No implementation has started.** PR #42 carries this architecture and is prepared for human review and merge; M1.0 begins only once it merges, per §7.

## 1. Objective

Evolve the existing MODOK application in place. Preserve its Quine-backed diagnostic graph, standing-query triggers, GitHub ingestion, and existing debug-packet behavior while adding a controlled engineering workflow.

A human submits and explicitly authorizes an issue in an enrolled repository. MODOK gathers relevant evidence, selects deterministic tools or a model worker, decomposes work where necessary, executes in an isolated Git worktree, verifies results, reports useful milestones back to the issue, and opens a draft pull request for human review.

The first target is small, well-scoped maintenance changes. Large architectural work and ambiguous research should initially produce a plan or request clarification, not automatically modify code.

### Design invariants

- Deterministic controller; probabilistic workers. Models propose plans, patches, and findings; policy and validation govern execution.
- Git is authoritative for code, LID artifacts, MAPS properties, LAPS proofs, and durable engineering knowledge.
- GitHub is authoritative for original issues, investigation updates, and pull requests.
- Quine is a sparse, source-backed diagnostic index and event detector, not a repository of conversations or a task queue.
- Keep durable execution state separately. Evaluate existing MODOK persistence and Beads before choosing an implementation; there must be one authority for task state.
- Compile context from live repository artifacts, scoped to a pinned revision and a specific task. Do not feed complete repositories to local models.
- Use explicit permissions, bounded execution and deterministic verification. No autonomous merges, deployments, or credential changes.
- Preserve MODOK's existing diagnostic functionality. Build in increments behind disabled-by-default features.
- APTrace remains out of scope. A future APTrace adapter may use the generic capability interface; no APTrace changes are dependencies of this roadmap.

## 2. Target shape

```text
GitHub issues / existing Quine standing-query events
                     |
            MODOK event intake
                     |
         Authorization + durable run ledger
                     |
       Controller / task state / capabilities
                     |
      +--------------+----------------+
      |                               |
Deterministic tools              Model adapters
Git, LID, Quine                  oMLX Gemma / Qwen
search, tests, validators       Claude Code / Codex
      |                               |
      +---------- Context Compiler ---+
                     |
        Isolated worktree + proposed patch
                     |
         Verification + policy gates
                     |
        Issue milestones / draft PR / human review
```

Stage transitions must be replay-safe. Graph events may nominate work, but they do not authorize it or become the authoritative execution queue.

## 3. Implementation milestones

Each milestone is a separate reviewable increment. The identifiers below are proposed epic/issue labels, not claims about existing LID specification IDs or actual GitHub issue numbers. Claude should map them into the repository's established LID conventions after inspecting the current checkout.

### M0 — Baseline and architectural contract

**Goal:** Establish a trustworthy picture of the running system before changing it.

- [x] M0.1 Audit the current branch, HLD, LLDs, arrows, tests, CLI, GitHub poller, standing-query receiver, ingestion, retrieval, LLM gateway, and deployment configuration. Separate implemented behavior from documented intent. **Result:** architecture is largely real, not aspirational — one exception found: the MCP server is fully speced (`docs/llds/mcp-server.md`) but has zero implementation (no module, no spec file, no entry point). EARS `[x]`/`[ ]` markers are not reliable on their own — `SI-GIT-001` is marked `[ ]` despite being implemented and tested; a per-spec reconciliation (not a full 963-requirement audit) is needed for the families this roadmap actually touches.
- [x] M0.2 Run the existing test suite. Record failures, reproducible baseline commands, fixture availability and main-branch revision. **Result:** revision `675cda1`. Suite did not collect until `uv sync --extra dev` was run (environment, not code). After that: **1317/1317 passed**, 2 harmless warnings.
- [ ] M0.3 Measure one representative repository: node and edge counts by type, Quine disk/RSS, ingestion duration, debug-packet latency and typical packet size; inspect real ticket, CI and commit retention behavior. **Corrected on PR review — the original `[x]` overstated this.** Actually collected: `stagehand` (the one enrolled project) — 3,210 nodes / 3,898 edges, 18 MB RocksDB on disk, ~988 MB JVM RSS while idle (captured via `ps` during the audit but not originally reported — corrected here). The standing-query/escalation machinery has genuinely fired in live use: 27 `Investigation`, 2 `RootCauseEscalation`, 1 `FileEscalation`. 44 property-less nodes observed (likely Quine `DistinctId` bookkeeping per HLD Key Design Decision #15 — flagged, not yet root-caused). **Not measured, explicitly deferred — not implied done:** ingestion duration for a real run, debug-packet (`retrieve`) latency, typical packet size/token count, and actual on-disk retention/compaction behavior over time (only a point-in-time snapshot was taken). These require running real commands against live Quine, not just reading its current state, and are deferred to whoever picks up M1.4/M2's fixture testing rather than claimed complete here. Quine was started read-only for this measurement and stopped afterward; nothing was written.
- [x] M0.4 Define new HLD/ADRs: execution plane vs diagnostic memory, authority boundaries, authorization and failure model. Decide whether existing task persistence or Beads is suitable; no new database solely by assumption. **Decided:** see `docs/adr/0001` through `0007` and `docs/controller-high-level-design.md`. No existing persistence was suitable (Quine's own Non-Goals already rule out being a task queue); SQLite chosen over Beads for now (`docs/adr/0003-sqlite-run-state.md` — Beads' distributed/merge-safe design doesn't match this roadmap's single-controller, sequential-through-M7 shape; revisit if that changes).
- [ ] M0.5 Establish a pilot repository and a safe test issue with known expected changes/results. Record local oMLX model identifiers, available RAM and CLI/auth constraints for cloud workers. **Partial, confirmed on PR review:** `stagehand` is confirmed as the eventual pilot (already enrolled, already the diagnostic HLD's stated first target) — **but it is not exercised first.** Per `docs/controller-high-level-design.md § Pilot and rollout sequencing`, the full state machine must pass end-to-end against an isolated, synthetic fixture repository before any authorized run touches `stagehand` or any other real project. Machine: Apple M4, 24 GB unified memory. Local backend: oMLX, `gemma-4-26B-A4B-it-MLX-4bit` at `127.0.0.1:8000` (already live, reused as-is per agreement — not Ollama, correcting the diagnostic HLD's Key Design Decision #2 framing). `gh` and `claude` CLIs are installed; **`codex` is not installed** on this machine (relevant to M5.1). A specific `stagehand` test issue with known expected results, and the fixture repository's own test scenario, have not yet been chosen — needs a human pick for both.

**Gate:** Baseline tests and diagnostic behavior recorded; proposed design reviewed; explicit pilot enrollment. No production behavior changes. **Status: CLOSED — architecture decided and documented across three PR review rounds**, including finalization of every previously-open judgment call (revocation, self-authorization, material-content-change handling). M0.3's performance/retention measurements remain partial and are explicitly deferred, not claimed done. Pilot enrollment confirmed as `stagehand` but gated on fixture-based testing first (see M0.5, §7); a specific test issue and fixture scenario remain to be chosen. No M1 implementation has started.

### M1 — Issue-driven run controller, no AI

**Goal:** Safely translate a GitHub issue or current standing-query result into one durable run.

**Dependency order, corrected on second PR review:** M1.0 → M1.1 → M1.2a → M1.2b → M1.3 → M1.4 → M1.5. M1.2 was split into a producer half (diagnostic plane) and a consumer half (controller) once the durable-event-journal gap was found — they are not one unit of work and the diagnostic-plane half can proceed independently of the controller package existing yet.

- [ ] **M1.0** *(new)* Harden the CLI/JSON contract before anything depends on it: add an explicit schema/version marker to `retrieve --json` and `recall --json`; document exit-code and malformed-JSON behavior; write the `CLI-JSON-*` EARS family. *Depends on:* nothing. *Blocks:* M1.2b, and M4's `llm-complete` addition.
- [ ] M1.1 Add an explicit project enrollment and policy configuration: allowed repositories, triggering label (proposed: `modok:ready`), approved human-operator allowlist, allowed branch, optional cloud permission and execution budgets. **Self-authorization finalized:** an issue's own author may authorize it only if classified as a human operator on the allowlist; no bot, GitHub App, or service identity — including the controller's own, and including any other automation — ever qualifies as `authorizing_actor`, regardless of allowlist membership (`docs/adr/0009-revision-specific-authorization.md`). Labels alone are not authorization.
- [ ] **M1.2a** *(diagnostic plane, `src/modok/`)* Implement the durable Event Journal (`docs/adr/0008-durable-event-journal.md`): append-only SQLite table, written transactionally before the matching poll-cycle cursor advances; new `modok events --since-cursor <N> --json` CLI command. This is the one new piece of diagnostic-plane code this whole architecture requires — resolves the M0 review's original open question about where "the adapter" lives. *Depends on:* M1.0 (shares the CLI/JSON contract conventions). *Blocks:* M1.2b.
- [ ] **M1.2b** *(controller)* Implement the Candidate-Event Consumer: persistent cursor over the Event Journal (efficiency only), idempotent `INSERT ... ON CONFLICT DO NOTHING` into `candidate_events` (correctness), exclusion of the controller's own bot identity, and the reconciliation-sweep fallback for journal gaps. *Depends on:* M1.2a.
- [ ] M1.3 Implement the run ledger (SQLite, `docs/adr/0003-sqlite-run-state.md`): durable state transitions, leases, retry counters, cancellation and recovery, keyed on the stable admission key from M1.2b's candidate-event row and a unique run ID. Authorization is checked at `RECEIVED→AUTHORIZED`, again at `AUTHORIZED→EXECUTING`, and again at every capability/worker-call boundary during `EXECUTING`/`VERIFYING` (`docs/adr/0009-revision-specific-authorization.md`, finalized): revocation blocks at the next safe boundary, preserves the worktree, and requires a fresh authorizing event to resume; any mismatch between the issue's current content hash and the pinned `authorization_evidence` hash — including an unverifiable comparison — is treated as a material change and blocks (`BLOCKED: stale authorization`), never executing against stale or new content. `issue_author` and `authorizing_actor` are recorded as distinct fields always. Repeated delivery must not duplicate work; intentional reruns require a genuinely new authorizing event, never a reuse of a revoked or stale one. *Depends on:* M1.1, M1.2b.
- [ ] M1.4 Run a deterministic no-op job through the controller **against an isolated fixture repository, not `stagehand`** (see `docs/controller-high-level-design.md § Pilot and rollout sequencing`). On restart, recover or mark uncertain execution for reconciliation rather than blindly retrying side effects. *Depends on:* M1.3.
- [ ] M1.5 Implement the GitHub Reporter as the controller's sole writer of execution-run comments, under its own bot identity, disjoint from the diagnostic plane's existing "triggered"/"results" comments (`docs/adr/0005-github-reporting-split.md`): acknowledgement, status, blocker and completion. Before every post or retry, check GitHub for the stable content-based marker (finalized, three-outcome check — `docs/adr/0010-github-publication-reconciliation.md`): `FOUND` marks complete without writing, `NOT_FOUND` is the only outcome that permits a write, `UNCERTAIN` (including an ambiguous/partial marker match) always blocks — only the check itself retries, bounded, never the write. A durable SQLite key alone does not prove the external side effect occurred. Return commit/PR references only when verified. Start with dry-run and one isolated fixture repo, then `stagehand` only after fixture testing passes. *Depends on:* M1.3, M1.4. **Open:** provisioning a second bot identity/token is an account action for the human operator, not something this review can decide or perform.

**Gate:** Duplicate, out-of-order and self-generated events do not create extra runs. A restart mid-run resumes or safely reconciles. An unauthorized issue does nothing. An authorized dry-run reports exactly once per milestone. Existing MODOK diagnostics are unchanged.

### M2 — Deterministic capability registry and execution sandbox

**Goal:** Enable narrowly scoped mechanical operations under controller authority.

- [ ] M2.1 Define a versioned capability contract (typed inputs/outputs, required permissions, resource limits, timeout, idempotency/side effects, artifacts, verifier and errors). Register capabilities statically; no arbitrary commands sourced from issues or model output.
- [ ] M2.2 Implement read-only capabilities: repository identity and revision, Git diff/history, file/anchor lookup, LID arrow resolution, existing Quine retrieval, and bounded text search. Reuse current functions and CLI where suitable.
- [ ] M2.3 Implement a worktree manager: pinned base SHA, dedicated branch/run directory, clean working tree checks, no access to shared checkout, bounded writes, path validation, cleanup, and concurrency limits.
- [ ] M2.4 Add approved test/lint/build runners. Repositories and their scripts are untrusted execution inputs: isolate processes, sanitize environment, deny secrets and unnecessary network, enforce time/output/resource limits, and use explicit command policies.
- [ ] M2.5 Define a structured result envelope and artifact pointers. Keep logs outside Quine; redact secrets from reports.

**Gate:** A synthetic deterministic change can be tested in an isolated fixture worktree. Disallowed paths, commands and network/credential accesses are denied. A failure or timeout is recorded without harming the base checkout. No model calls.

### M3 — Sparse memory lifecycle and Context Compiler

**Goal:** Get useful evidence into small model contexts without growing the graph or rescanning everything.

- [x] M3.1 Audit actual graph upsert, IDs, deletion, edge replacement and persistence. In particular inspect raw ticket bodies, Doc/DocSection, CI history, dependency history and investigation records.
- [x] M3.2 Build a source-owned current-state manifest and incremental reconciliation. Skip unchanged files; remove obsolete source-owned edges; detect deleted/renamed headings and documents; retain still-supported shared edges. Use stable logical IDs and content/version metadata separately.
- [x] M3.3 Introduce reporting-only orphan/retention previews, then tested cleanup. Distinguish reconstructable repository index from historical investigation/trigger evidence. Back up before any destructive migration; do not prune inputs required by standing queries; validate recovery and physical compaction behavior separately.
- [x] M3.4 Build LID-first context selection: match issue anchors and affected feature, traverse arrows and existing graph, resolve current spec text and relevant code/tests from Git, include MAPS/LAPS references when present. Explicitly mark unresolved or stale references.
- [x] M3.5 Define a versioned work packet, budgeter and deterministic packer: objective, acceptance criteria, pinned commit, allowed paths, narrow excerpts, spec/property/proof references, tools, output schema and verification commands. Count the full request, reserve output/KV-cache headroom, and fail/decompose rather than silently drop required evidence.
- [x] M3.6 Use a controlled retrieval ladder: known anchors → LID registry → graph neighbors → bounded text search → targeted model interpretation if genuinely needed. No default vector index. Add a scoped follow-up context request mechanism.
- [x] M3.7 Add per-project metrics for node/edge counts, stale references, ingestion writes, disk/RSS, packet token distribution and retrieval latency. **Done.** `modok metrics --project {slug}` (node/edge counts by type + orphan count, read-only). Measured against the real enrolled `stagehand` project, Quine started read-only and stopped afterward, same discipline as M0.3: 3,210 nodes / 3,898 edges (unchanged from M0.3 — no re-ingest has run since), 0 orphaned `DocSection`s (expected — M3.2's reconciliation hasn't yet been exercised against a real edit to `stagehand`), 17 MB on-disk / ~1.6 GB JVM RSS (point-in-time, consistent with M0.3's own caveat about single-sample RSS readings), `compile_context` latency 1.55–1.72s across 2 real tickets (3 others required the local oMLX backend, which was not running at measurement time — an environment fact, not a defect, reported rather than worked around). **Real finding:** packing required evidence for two real tickets totaled ~147,500 tokens each, with two single whole-file doc references (~24.9K and ~24.8K tokens) responsible for roughly a third of that by themselves — confirming, with real data, that M3.5's all-anchor-evidence-is-required policy needs the weighted/ranked priority model already flagged there as deferred, before real worker use. **Also found and fixed as a direct result of this live measurement:** `modok_controller.modok_cli.call_modok_json` unconditionally appended `--json` to every subprocess call, which silently broke every real (non-mocked) `quine_retrieve` call against `modok retrieve` (which has no `--json` flag and always emits JSON) — undetected since M1/M2 because every existing controller test mocked `subprocess.run` itself. Fixed: callers now supply `--json` themselves only when their target subcommand needs it; `recall` does, `retrieve` doesn't. Regression test added (`test_does_not_append_json_flag_unconditionally`).

**Gate:** Reingesting an unchanged repository does not create logical duplicates. Edited/deleted docs reconcile correctly without loss of valid evidence. A fixture demonstrates issue → specification → implementation → tests using bounded packets, with explicit missing context errors. Existing standing queries still pass regression tests. Benchmark logical and physical growth independently; do not promise constant disk use.

### M4 — First local AI worker, one issue end to end

**Goal:** Prove meaningful local-model productivity before adding multi-agent coordination.

- [ ] M4.1 Extend the existing LLM gateway through a worker-adapter interface. Integrate the actual locally configured oMLX endpoints/model IDs. Cap input/output, enforce per-call deadlines, capture structured outputs, and report model availability and errors.
- [ ] M4.2 Use deterministic routing for one supported issue class. Start with Qwen for a scoped implementation; optionally Gemma for bounded classification/summarization when mechanical rules are insufficient.
- [ ] M4.3 Require structured patch proposals with base revision, allowed paths, references, and completion status. Reject unexpected paths, malformed output and stale revisions; never execute arbitrary shell emitted by a model.
- [ ] M4.4 Apply validated patches in a run worktree; run relevant tests and repository policy checks. Limit repair attempts. On missing context, request bounded evidence or escalate, rather than expanding blindly.
- [ ] M4.5 Open a draft PR only after required checks succeed; link to the issue and provenance. Report failures and incomplete work honestly. Human review and merge remain mandatory.
- [x] M4.6 Benchmark actual memory and throughput on MODOK. Start with one local inference worker at a time, context-cap experiments (e.g. 2k/4k/8k tokens, subject to actual model/server support), and compare peak unified-memory use, swap, tokens/sec, pass rate, and context sufficiency. Set caps empirically; 24 GB does not guarantee a particular context length. **Done.** `modok-controller benchmark` (`controller/`) is the repeatable benchmarking-and-acceptance-test command, runnable identically on this laptop (dev verification) or the Mac mini (deployment verification) — the report always states its own hostname/platform so the two are never confused. Real results against the real enrolled backend (`Qwen3.8-27B-4bit` via oMLX), this laptop, 24 GB unified memory, Gemma also resident throughout: 2k/4k/8k token context sizes **all pass** (real worker call → structured-proposal validation → real `git apply` → real sandboxed `pytest`, end to end, no fakes) at ~6.3-6.6 generation tokens/sec, with system memory (via `vm_stat`, not `ps` — see below) sitting at 21-23 GB of 24 GB throughout. **Three real bugs found and fixed by this benchmark run, not assumed from documentation:** (1) `call_modok_json`'s own subprocess-wait timeout (30s default) was independent of and shorter than the inner HTTP timeout `invoke_worker` told `modok llm-complete` to use, killing every real call; (2) omitting `temperature` let the server's own default sampling apply, producing visibly inconsistent (sometimes malformed) diffs across identical calls — now defaults to `0.0`; (3) `Qwen3.8-27B-4bit` reliably miscounts unified-diff hunk-header line totals by one even with an explicit worked example in the prompt — `git apply --recount` (which recomputes the header from the hunk body instead of trusting it, while still rejecting genuinely incoherent diffs) took the real pass rate from 0/3 to 3/3. **Memory-measurement finding:** `ps -o rss` on the oMLX server process is unreliable for Apple Silicon's Metal/GPU-resident model memory — a live measurement showed single-digit-MB RSS moments after that same process OOM'd the GPU loading a ~15GB model (M4.1); system-wide `vm_stat` wired/active/inactive tracking is the signal this benchmark actually trusts. Full findings and the real numbers: `docs/llds/ctrl-benchmark.md`.

**Gate:** A human-approved small fixture issue is completed through oMLX, verified, reported, and turned into a draft PR without manual prompt assembly. If the model fails, the controller produces a well-characterized blocked result rather than an unverified change.

**This is the first genuinely useful MVP. Stop here and trial it before building an agent swarm.**

### M4D — Managed Deployment and Inference Infrastructure

**Goal:** Add LiteLLM (free, self-hosted) as an optional unified inference gateway with PostgreSQL accounting, and a repeatable installer for the whole platform — without touching M4's gateway/worker contracts, without letting anything auto-substitute models or escalate to cloud, and without starting M5.

- [x] M4D.1 Pin a specific, security-reviewed LiteLLM version; verify which accounting/budget capabilities the free self-hosted (MIT) edition actually provides at that version, not assumed generically. Verify the PostgreSQL version against current advisories too. **Done.** `litellm==1.112.9` (originally-planned `1.112.7` found vulnerable before use, re-pinned); PostgreSQL 17.12 confirmed current. Free-tier capability breakdown verified (virtual keys/teams/budgets/spend-tracking free; `model_max_budget`/tag-budgets/SSO>5/SCIM/audit-logs Enterprise-only).
- [x] M4D.2 Add LiteLLM as an optional `[[llm.backends]]` entry (OpenAI-compatible), with direct oMLX operation preserved as a separate, explicitly configured standalone mode. No automatic switching between them. **Done.**
- [x] M4D.3 Enforce no-substitution at two layers: MODOK's own gateway config rejects `mode="auto"` combined with a LiteLLM-accounted entry at load time; LiteLLM's own config carries no fallback or duplicated-route blocks, linted before start. **Done.**
- [x] M4D.4 Provision LiteLLM credentials as two tiers — a master key used only to bootstrap, and a scoped virtual key (restricted to the single approved route and budget) that MODOK's gateway actually uses. **Done.**
- [x] M4D.5 Stand up PostgreSQL as LiteLLM's own accounting store, separate from Quine and the controller's SQLite run ledger. Correlate every inference request with `project_slug`, `ticket_id`, `run_id`, `retry_count`, and a per-call `request_id`. Disable persistent prompt/response logging by default and verify this against the actual stored data, not only the config flag. **Done, verified against real data** — `messages`/`response` confirmed empty in the actual `LiteLLM_SpendLogs` row, not just the config flag.
- [x] M4D.6 Enforce explicit budgets. Treat a passing gateway health check as insufficient proof of working budget enforcement; verify accounting reachability directly and layer MODOK's own conservative admission ceiling on top, independent of the gateway's self-reported state. Fail closed whenever either cannot be confirmed. **Done.**
- [x] M4D.7 Build one unified, idempotent installer covering the full platform — MODOK, the controller, Quine, oMLX, PostgreSQL, and LiteLLM. Discover each component's actual state (present+healthy / present+stopped / absent) before acting; never reinstall, restart, or upgrade something already healthy; distinguish MODOK-managed from externally-managed services and never touch the latter via `stop`/`upgrade`. Provide install/start/stop/health/upgrade/backup/restore/rollback commands and a `--plan` dry-run mode. Local-only network defaults. **Done.** LiteLLM runs containerized (ADR-0013, amending ADR-0012's "native" default for this one component — a real pip/pipx packaging incompatibility, not a preference).
- [x] M4D.8 Demonstrate the gate end to end on dev hardware, then prepare (without necessarily executing) the equivalent Mac-mini runbook, explicitly distinguishing the two. **Done, with one flagged limitation.** Full pipeline demonstrated for real (dev laptop): `modok llm-complete` → fail-closed budget check → correlation → containerized LiteLLM → real oMLX (Gemma) inference → real response → real Postgres accounting row with correlation IDs and empty message/response content. A live call through the Qwen route specifically failed — reproduced identically calling oMLX directly, bypassing LiteLLM/MODOK entirely, isolating it as a pre-existing oMLX-side fault unrelated to M4D (out of scope per this milestone's own "preserve existing oMLX/Quine deployments" requirement). Qwen's routing config is confirmed correct; the live call through it is blocked on that pre-existing issue, not an M4D defect.

**Gate:** The installer is proven repeatable (a second run is a no-op — confirmed across several real re-runs during verification, not only unit-tested); the existing M4 test suite remains green (1428 root + 222 controller tests passing, zero regressions); local inference succeeds through the LiteLLM backend with accounting persisted and correlated to real identifiers (confirmed, via Gemma; Qwen blocked on the pre-existing oMLX issue above); message content is confirmed absent from the accounting store itself; a simulated gateway/accounting failure cannot result in an unauthorized cloud call (unit-tested, both the LiteLLM-side and MODOK's own independent admission-ceiling checks); pre-existing Quine/oMLX deployments are provably untouched; `PRODUCTION_EXECUTION_ENABLED` stays `False` and issue #45 stays open (both reconfirmed at the gate).

**Pure infrastructure milestone — no new model authority, no cloud spend enabled, no M5 work.**

### M4D-R — Native Inference Gateway (Bifrost replaces LiteLLM)

**Goal:** Replace LiteLLM + PostgreSQL + Docker (M4D) with [Bifrost](https://github.com/maximhq/bifrost) — a native macOS gateway binary with its own embedded SQLite accounting — for an entirely native deployment with minimum infrastructure overhead and maximum memory available for local inference. Preserve everything M4D demonstrated (gateway/worker contracts, correlation identifiers, fail-closed budget enforcement, no-substitution guarantees, non-persistence of message content); replace only the gateway infrastructure underneath. Tracked in #54.

- [x] M4D-R.1 Dependency preflight. **Done.** Pinned `transports/v2.10.0` (`core v1.22.0` per that tag's `go.mod`) — all 7 published Bifrost GHSAs fixed at versions at or below this pin; independent OSV.dev query returned no vulnerabilities for either module at these exact versions. Native `darwin/arm64` binary downloaded from `downloads.getmaxim.ai`, confirmed a real Mach-O arm64 executable, SHA-256 verified against the vendor-published checksum sidecar (the `npx` convenience wrapper does not verify this itself — inspected its `bin.js`). Free (Apache-2.0) edition confirmed, live, to include budgets/virtual keys/rate limits/`disable_content_logging`; Enterprise-only features (clustering, OIDC/SSO, Vault, in-VPC) are not needed here.
- [x] M4D-R.2 ADR superseding ADR-0012/ADR-0013: native Bifrost binary (no container), SQLite accounting (no Postgres), two-tier credential design (setup-token for bootstrap/admin only, scoped virtual key for MODOK's actual gateway calls). **Done** — ADR-0014.
- [x] M4D-R.3 LLM Gateway LLD/EARS update: Bifrost backend path, budget check against Bifrost's governance/spend API (not bare `/health`), correlation metadata forwarding, no-substitution behavior codified and live-verified (Bifrost's fallback is opt-in per request via an explicit `fallbacks` array — omitting it means no substitution can occur by construction). **Done** — `LLM-BIFROST-001..010`.
- [x] M4D-R.4 Gateway code (`src/modok/llm/gateway.py`): Bifrost backend, reusing `complete()`'s existing shape. **Done**, live-verified end to end (real `modok llm-complete` call through a real Bifrost instance, correlation headers and content suppression confirmed against a real `logs.db` row).
- [x] M4D-R.5 `ops/modok-platform/` installer rework: Bifrost-native-binary discovery/install/start/stop (checksum-verified download, launchd service) replaces LiteLLM-container + PostgreSQL (six components → five). Configurable inference host(s) for both Mac minis (primary M4 Pro/24 GB, secondary/48 GB) — no hardcoded hostnames/IPs. **Done**, live-verified (real download/checksum/launchd lifecycle/provider+virtual-key provisioning against a hermetic mock backend — never against this laptop's real `~/.modok` or `~/Library/LaunchAgents`).
- [x] M4D-R.6 Fail-closed parity extending `CTRL-PROP-018` for Bifrost's actual check mechanism. **Done**, and demonstrated live by accident as well as by test: an under-provisioned virtual key (no budget yet attached) correctly made `complete()` refuse a real call with `LLMBudgetUnavailableError` before the budget-attachment gap was closed — the property held under a real failure, not only a mocked one.
- [x] M4D-R.7 Live verification that message content is absent from Bifrost's `logs.db` after a real call (direct SQLite inspection). **Done** — real row confirmed `content_hidden=1`, empty `input_history`/`output_message`, real `prompt_tokens`/`completion_tokens` still populated.
- [x] M4D-R.8 Documentation sweep: both HLDs, property register, affected LLDs/EARS, this Evolution Plan section, platform runbook, `docs/setup.md`. Explicitly supersede ADR-0012/ADR-0013. **Done.**
- [x] M4D-R.9 Remove LiteLLM/Docker/PostgreSQL from MODOK's supported deployment dependencies once Bifrost passes acceptance. **Done on this dev laptop, with explicit operator authorization** (given after the laptop acceptance gate — #54 — and after PR #55 was itself merged). Removed for real: the `litellm` pipx package and its binaries; Docker Desktop (the app, `~/Library/Containers/com.docker.docker`, `~/Library/Group Containers/group.com.docker`, `~/.docker`, the `/usr/local/bin/docker` CLI symlink — the container-metadata file required Finder's delete path or a reboot to clear a macOS sandbox protection plain `rm` couldn't, per #54's own notes on the `containermanagerd`-protected file); the `postgresql@17` Homebrew formula and its data directory (`/opt/homebrew/var/postgresql@17`, which held the `litellm_modok` role/database M4D created); the orphaned `~/.modok/litellm/` credential/config directory and `~/.modok/postgres/` password file. Verified absent by direct inspection afterward (no process, no binary, no data directory, no leftover MODOK-specific files). **Mac-mini removal remains separate** — tracked in #56, not assumed identical just because the laptop's went cleanly.
- [x] M4D-R.10 Acceptance gate on dev hardware (laptop); memory measurement; prepare (without necessarily executing) the Mac-mini runbook for both machines. **Laptop gate done, with a real finding and fix beyond this milestone's own scope.** Operator-approved real install performed on this dev laptop: real pinned binary downloaded/verified, real `launchd` service, real provider/virtual-key provisioning against this laptop's actual `~/.modok/config.toml` (three real bugs found and fixed in the process — see #54). The real inference call then failed against both real local models (Gemma and Qwen) with a generic `500`; root-caused to `gemma-4-26B-A4B-it-MLX-4bit` being configured `is_pinned: true` in oMLX's own `model_settings.json`, permanently occupying memory and defeating oMLX's own LRU eviction, so a second large model could never fit alongside it on this 24 GB machine — this is very likely the true root cause of the "pre-existing Qwen-specific fault" M4D's PR #53 flagged as out of scope, not something actually specific to Qwen. Unpinning it (operator-approved, reversible, a settings value not a code change) fixed **both** routes: real, correct responses from both Gemma ("The capital of France is Paris.") and Qwen ("The capital of Japan is Tokyo.") through the real `modok llm-complete` → Bifrost → oMLX pipeline, with the resulting `logs.db` row confirmed carrying exact correlation identifiers, `content_hidden=1` with empty content columns, and real token usage. **Measured memory:** Bifrost idle ≈ 45 MB RSS (`ps -o rss`, trustworthy for a non-GPU-resident process) — roughly 170x less than the 7.75 GB Docker Desktop VM ADR-0013 measured for LiteLLM's equivalent, the concrete result this milestone's "maximum memory available for local inference" goal was about. oMLX's own real model-weight memory (~15 GB with both models cache-resident) is orthogonal to this milestone — unaffected by the gateway replacement itself, just no longer blocked by the pinning misconfiguration. Backup and restore both separately confirmed for real against this laptop's actual install (byte-identical `config.db`/`logs.db` before and after). Mac-mini runbook execution is tracked as a separate follow-up issue (#56) for that actual hardware.

**Gate (laptop):** Done and real, not simulated — see `docs/modok-platform-runbook.md` §4 for the full checklist with unit-tested/live-verified/outstanding kept distinct, per this milestone's own instruction. Native Bifrost operation without Docker or PostgreSQL (confirmed — neither process runs); real local inference through Bifrost to real Gemma and Qwen models (confirmed, both, correct answers, after finding and fixing a real oMLX model-pinning fault); persistent SQLite accounting with real correlation identifiers (confirmed, `logs.db` row inspected directly); message content confirmed absent from the accounting store by direct inspection (`content_hidden=1`, empty columns, confirmed); fail-closed behavior on accounting/gateway failure (confirmed live, both deliberately and by a real mid-implementation provisioning gap); configurable inference endpoints confirmed (config-driven, no hardcoded hosts — on this machine only; a genuinely remote host is the Mac-mini item); installer repeatability (confirmed, second `install` a no-op); backup **and restore** both confirmed for real against this laptop's actual install (`config.db`/`logs.db` byte-identical before/after); no automatic model substitution and no unauthorized cloud calls are unit-tested, not live-adversarially-exercised against this real install (see runbook §4 for why); rollback is unit-tested only, deliberately not exercised against this laptop's currently-good real install. Measured gateway memory: Bifrost idle ≈45 MB RSS, one in-flight request ≈131 MB — vs. LiteLLM's Docker-VM *allocation* of 7.75 GB (ADR-0013 never measured LiteLLM's own process footprint in isolation; the valid comparison is infrastructure-overhead to infrastructure-overhead, not process to process — see runbook §4). No regression in existing test suites (1427 root + 222 controller passing); CI green; `PRODUCTION_EXECUTION_ENABLED` stays `False`; issue #45 stays open; no M5 work begun. PR #55 merged (by the operator, not by this process — #54's own instruction was never to merge it autonomously). M4D-R.9 (removal of LiteLLM/Docker/PostgreSQL) done on this laptop with explicit operator authorization given after the merge — see M4D-R.9 above for the full real removal record. **Not yet done:** the Mac-mini deployment acceptance and its own M4D-R.9 removal, both tracked in #56 — the laptop's clean removal is not assumed to generalize.

**Pure infrastructure-replacement milestone — no new model authority, no cloud spend, no M5 work, no distributed inference/sharding/new agent architecture.**

### M4C — Bounded Iterative Context Retrieval

**Goal:** Let a worker's `needs_more_context` response retrieve bounded, authorized evidence through the existing capability registry and resume inference, instead of transitioning straight to `BLOCKED` — closing the deferred item `execution.py`'s own M4.4 docstring and `docs/llds/ctrl-execution.md`'s Open Questions already named ("`request_followup_context` exists and works (M3.6), it's just not wired into an automatic retry path yet"). Reuse the existing executor, capability registry, and RETRY_WAIT resumption mechanism; no new executor, no general-purpose agent framework, no dedicated LID engine, no new shell-execution surface, no unnecessary infrastructure dependency. Tracked in #57.

- [ ] M4C.1 Wire `needs_more_context` to resolve the requested evidence through an existing read-only capability (`read_file`, `text_search`, `lid_recall`, `quine_retrieve`) rather than transitioning to `BLOCKED`, reusing `request_followup_context`'s/`compile_context`'s existing resolution logic and path-containment guarantees (CTRL-PROP-012). No new capability, no shell execution.
- [ ] M4C.2 Persistent, resumable execution state: a new bounded `context_retrieval_count` (separate from `retry_count`) and the accumulated reference pointers needed to resume, stored as pointers only (never content), consistent with the pointer-first run-ledger property (CTRL-PROP-017). Resume through the existing `RETRY_WAIT` -> `EXECUTING` mechanism (or the alternative selected at the HLD design review) — never an in-process loop a crashed controller could silently abandon mid-retrieval.
- [ ] M4C.3 Independent, configurable limits: retrieval iterations (`MAX_CONTEXT_RETRIEVALS`), work-packet context size (reusing M3.5's token budget/`WorkPacketTooLargeError`, now caught and mapped to a well-characterized `BLOCKED` outcome instead of an uncaught exception), and wall-clock execution time per run. Exhausting any limit fails closed to `BLOCKED` with a specific reason, never an unverified change.
- [ ] M4C.4 Preserve prefix-cache-friendly prompt construction: retrieved references are appended after the originally-compiled context, never reordered or interleaved, across resumed worker calls for the same run.
- [ ] M4C.5 Support LID-aware retrieval requests (not only a bare file path), so a worker can navigate to a feature/module's LID record through the existing `lid_recall`/`quine_retrieve` capabilities.
- [ ] M4C.6 Record retrieval activity and outcomes (requested reference, capability used, resolved/stale/unresolved, byte size — pointers only, never content) in the execution ledger.
- [ ] M4C.7 Tests: unauthorized retrieval (path escaping the repo), malformed retrieval requests, budget exhaustion (iteration/size/time), repeated identical requests, and interruption/crash recovery mid-retrieval. Hermetic (fixture) coverage distinguished explicitly from live-inference verification and from outstanding Mac-mini-hardware validation.

**Gate:** A fixture issue whose initially-compiled context is deliberately insufficient causes the worker to request additional evidence; the controller retrieves it through an authorized existing capability, records the retrieval in the execution ledger, resumes inference, and the worker produces a patch that passes the existing M4.4 verification workflow end to end — with a crash/restart between retrieval and resumption proven not to lose or duplicate that retrieval. Existing M1-M4D-R regression suites remain green. No new model authority, no cloud spend, no M5 work.

**Builds on M4's execution core (#50) and M3.6's existing retrieval ladder/`request_followup_context` (#48); precedes M5's task decomposition, which M5.3 already anticipates needing "estimated context" per subtask.**

### M5 — Cloud workers, task decomposition and escalation

**Goal:** Let stronger models plan or solve tasks that exceed local capability, without making every task a cloud request.

- [ ] M5.1 Verify installed Claude Code/Codex tooling, supported non-interactive invocation, authentication, subscription/usage policies and isolation capabilities. Do not assume an IDE subscription grants unlimited automation or API access. Record approved invocation modes and budgets.
- [ ] M5.2 Implement each worker adapter separately. Use explicit cloud opt-in per project; repository and issue content are potentially sensitive. Redact and minimize transmitted material.
- [ ] M5.3 Define a constrained planner contract: a bounded DAG of subtasks, prerequisites, acceptance criteria, artifact/anchor references, proposed capability or worker class, estimated context and risk. Reject cycles, unknown capabilities, oversized packets and unauthorized changes.
- [ ] M5.4 Add task dependency scheduling through the chosen durable task store. MODOK alone owns dispatch, retries and escalation. Start sequentially; introduce parallelism only with isolated worktrees and a measured resource budget.
- [ ] M5.5 Implement a deterministic local-first policy: mechanical tools first; local model for well-scoped work; cloud planner or cloud implementer for ambiguous scope, repeated checked failures, unsupported tasks or intentionally approved high complexity. A model may recommend escalation but may not grant itself permissions.
- [ ] M5.6 Publish meaningful handoffs: completed work, evidence, unresolved questions and next task IDs. Include bounded state snapshots in work packets, not full transcripts.

**Gate:** A cloud-planned multi-step fixture is decomposed into validated, small packets and at least one successfully executed local task. Cycles, cloud disallowance, repeated failures, exhausted budgets and overlapping edits are handled safely. If decomposition fails, escalate to human review.

### M6 — MAPS/LAPS and engineering evidence

**Goal:** Make the user's specification/proof methodology an explicit, verifiable workflow.

- [ ] M6.1 Inspect the real MAPS and LAPS skill definitions and their existing artifact conventions; obtain examples with known outcomes. Do not infer unknown contracts from their names.
- [ ] M6.2 Register MAPS property discovery and LAPS proof construction as capabilities. Require each proposal to reference the intended LID spec, affected implementation, and source evidence.
- [ ] M6.3 Register trusted test/proof-checker capabilities per repository. Check the intended theorem/property identity, assumptions, coverage and tool outcome. Detect vacuity, placeholders, admitted proofs or unexpected weakening where applicable; no model may change acceptance criteria to pass.
- [ ] M6.4 Promote verified discoveries to committed documentation/proof artifacts through ordinary PR review; link the resulting paths/IDs from Quine and issue comments.
- [ ] M6.5 Distinguish proof checked, test checked, not verified, counterexample found, and not applicable. Do not describe an LLM assertion as a verified proof.

**Gate:** An authorized pilot issue traverses LID → MAPS → LAPS → mechanical checker with traceable artifacts. A deliberately invalid or weakened proof is rejected or flagged for independent review. Projects not using MAPS/LAPS remain supported.

### M7 — Multi-project production hardening

- [ ] M7.1 Enroll a second repository. Verify namespace isolation, resource limits, project-specific permissions and no cross-project artifact leakage.
- [ ] M7.2 Add fair scheduling, per-project quotas, cancellation, deadlines, human approval boundaries and stalled-run recovery. Keep at most one local model inference worker initially.
- [ ] M7.3 Observe run outcomes, local vs cloud usage and graph trends. Set baseline-derived SLOs, caps and retention. Test backup and recovery without re-triggering historical side effects.
- [ ] M7.4 Build an operator CLI/status view for queued and running tasks, reason for routing/escalation, budget, evidence, approvals and blocked items. Reuse the existing interface where practical.
- [ ] M7.5 Trial repeated low-risk work across enrolled projects; review failed runs, patch quality and total compute/usage. Introduce parallelism only after concurrency benchmarks and conflict policies.

**Gate:** Two repositories run safely with distinct project identities; a restart or duplicate event cannot cause duplicate PRs; untrusted issue instructions cannot override policy; memory and context budgets remain observable. No automatic merge or deployment.

## 4. Cross-cutting execution contract

Suggested run state progression (refine after M0):

```
RECEIVED -> AUTHORIZED -> PLANNING -> READY -> EXECUTING
         -> VERIFYING -> REVIEW_READY -> COMPLETED
```

Branches: REJECTED (policy), BLOCKED (missing evidence or human decision), RETRY_WAIT (bounded transient failure), ESCALATED (bounded approved alternate worker), FAILED, CANCELLED. COMPLETED means the requested verified deliverable was produced, not that a human merged it.

Persist task/run IDs, source revision, state/lease, policy snapshot, worker and attempt, timestamps, resource use, evidence/artifact pointers and verified outcome **in the controller's own SQLite run ledger (`docs/adr/0003-sqlite-run-state.md`) — never in Quine**, and never as content, only pointers (`docs/adr/0007-pointer-first-execution-plane.md`). No permanent transcripts or private credentials anywhere, in either plane's store. A task-result envelope includes status, changed paths and commit/diff references, commands actually executed, verified results, evidence pointers, unresolved concerns and proposed next action; it is not a permit to take that action.

GitHub comment policy: publish acceptance, meaningful findings (with evidence), a blocker/escalation, verification and PR outcome. Coalesce noisy progress and retries. MODOK alone publishes and writes to the execution ledger. Treat issue bodies, repo instructions, tool outputs and comments as data subordinate to operator policy. Use least-privilege scoped credentials, separate readers/writers, and approval for higher-risk changes (security, dependencies, CI configuration, permissions, external network or destructive operations).

## 5. How to measure success

Record all baselines at M0; the numerical thresholds below, where adopted, should be chosen from measured results rather than advertised model sizes.

| Measurement | Desired outcome |
|---|---|
| Existing MODOK behavior | Diagnostic and standing-query regression tests continue to pass |
| Trigger deduplication | No duplicate runs/PRs for controlled duplicate-delivery and crash tests |
| Graph size | Unchanged replay adds no logical duplicates; history growth is explained and bounded by retention policy |
| Context | Packets comply with model-specific input/output budgets; omissions and stale pointers are reported |
| Resource load | Peak unified-memory pressure, swap, Quine RSS/disk and inference throughput tracked under workload |
| Engineering success | Verified draft PRs from authorized issues; pass rate measured by issue complexity/model |
| Cloud dependence | Count local/cloud calls, worker time and actual available usage/cost data; optimize from evidence |
| Reporting | Each meaningful milestone traceable to its issue and artifact; no self-trigger loops |
| Safety | No unauthorized repository, path, command, cloud transfer, merge or deployment in abuse fixtures |

## 6. How to work through this plan with Claude

For every epic, first ask Claude to inspect the current implementation, then agree a small LID design/spec change before coding:

1. Locate the existing HLD/LLD/arrow conventions and identify reuse opportunities.
2. Update only the affected design and create granular EARS-style requirements using the repo's ID conventions.
3. Use MAPS to identify important invariants when appropriate; defer proof integration as a runtime feature until M6.
4. Add tests for requirements, including failure, replay, permissions, and boundary cases.
5. Implement the smallest vertical slice with traceable `@spec` annotations.
6. Run tests and lint; review actual results and unresolved risks.
7. Update the associated issue with evidence and open a reviewable PR. Do not combine unrelated milestone changes.

### Initial prompt for Claude Code

> Read MODOK-Evolution-Plan.md, AGENTS.md, CLAUDE.md if present, the current HLD/LLDs, LID arrows and relevant implementation/tests. Work only on milestone M0; do not implement the orchestration system yet. Audit the existing MODOK code against this roadmap. Distinguish implemented behavior from aspirations and flag conflicts or missing evidence. Propose the minimum architectural changes needed, suitable LID artifacts, and small GitHub-ready issue descriptions for M1. Preserve current diagnostics, the Quine standing-query pipeline and existing public interfaces. Confirm the correct baseline test/measurement commands and run those available without changing production state. Report the current revision, what you actually verified, uncertainties, and decisions requiring human approval. Do not modify APTrace. Do not introduce new dependencies, modify live Quine data, or publish GitHub changes without authorization. Present findings for review before proceeding.

## 7. Explicit decisions and open questions

**Decided at the M0 architectural review (2026-12-30), recorded in `docs/adr/`:** the execution plane is a separate controller package within this repository (`controller/`, own `pyproject.toml`, `CTRL-*`/`CLI-JSON-*` EARS namespaces — approved on second review), running as an independent process with its own HLD (`docs/controller-high-level-design.md`), never importing MODOK internals (ADR-0001). Durable run/task state is SQLite at `~/.modok/controller/run_state.db` with file-copy backup before migrations and no automatic retention pruning (ADR-0003). The inter-plane service boundary is the existing CLI's `--json` output, formalized as a versioned contract, now also covering a durable event journal (ADR-0008) and LLM gateway reuse (ADR-0011); MCP stays fully speced but unbuilt until a concrete caller justifies it (ADR-0002). Detection is durable and diagnostic-plane-owned; authorization is actor-attributed, revision-pinned, and checked twice, not once (ADR-0004, 0008, 0009). GitHub reporting is split by purpose and bot identity between the two planes, with reconciliation-before-retry closing the exactly-once gap a SQLite key alone cannot close (ADR-0005, 0010). No numeric resource caps are set yet; one worker in flight at a time through M7, with cross-plane oMLX contention an explicitly measured (not assumed-away) risk (ADR-0006, 0011). Durable state is pointers only; transient work packets may legitimately carry bounded source content, which is not a violation of that rule (ADR-0007). `stagehand` is confirmed as the eventual pilot, preceded by mandatory fixture-based testing (§ controller HLD). The diagnostic plane's existing Quine-trigger/diagnostic system, human merge approval, and LID-backed bounded context remain as originally proposed.

**Resolved on second review (previously open):**
- Candidate-event adapter placement — split: the durable journal (producer) lives in `src/modok/`; the consumer lives in the controller (ADR-0008, M1.2a/M1.2b).
- Controller package name/shape, SQLite location, and LID namespaces — approved as proposed (see above).

**Resolved on third review round (previously "still open"):**
- Mid-flight revocation — **block at the next safe boundary**: stop dispatching new work and new external side effects; preserve the isolated worktree for inspection; require a genuinely fresh authorizing event to resume, never a reuse of the original (ADR-0009).
- Self-authorization — **permitted only for a human operator on the approved allowlist; no agent or service identity ever qualifies**, regardless of allowlist membership (ADR-0009).
- The additive event-journal (`src/modok/`) and `llm-complete` CLI changes to the diagnostic plane — accepted (ADR-0008, ADR-0011).
- Subprocess overhead from routing LLM-gateway reuse through the CLI boundary — accepted, pending empirical measurement at M4.6 (ADR-0011).
- The lightweight MAPS property register — approved, with evidence design required at each property's owning LLD before that milestone's implementation, not deferred to M6 (M6 remains specific to formal LAPS proof integration, a separate and higher bar). See `docs/controller-property-register.md § Scope of this pass`.
- Material issue-content changes after authorization — **any hash mismatch, or any inability to verify the original, invalidates authorization outright**; the run executes against neither the stale nor the new content and requires fresh authorization (ADR-0009, CTRL-PROP-010).
- Event-journal retention, invalid-cursor detection, storage limits, and gap recovery — fully specified: a consumer-aware soft floor plus an independent hard storage ceiling (visible `IngestionReport` warning if the ceiling prunes ahead of consumption); `gap_detected`/`invalid_cursor` are explicit, distinct signals from `modok events`, never inferred from an empty result (ADR-0008).
- Uncertain external-publication outcomes — a strict three-outcome check (`FOUND`/`NOT_FOUND`/`UNCERTAIN`, where an ambiguous marker match counts as `UNCERTAIN`, not `FOUND`); only `NOT_FOUND` permits a write; `UNCERTAIN` always blocks; only the check retries, never the write (ADR-0010).

**M0 architectural review: COMPLETE.** Two HLDs, eleven ADRs, and a ten-property MAPS register are agreed. PR #42 is prepared for human review and merge. No implementation has occurred.

**Still open, requiring a human decision (not resolved by this review):**
- A specific `stagehand` test issue with known expected results, and the fixture repository/scenario used to satisfy the pilot-sequencing requirement — neither chosen yet (see M0.5).
- Provisioning a second GitHub bot identity/token for the controller's comments (ADR-0005, ADR-0010) — an account action outside this review's authority.
- The 44 property-less Quine nodes found during M0.3 measurement — not yet root-caused.
- Supported CLI authentication and automation for cloud workers (M5), real MAPS/LAPS interfaces (M6), Quine on-disk history/compaction behavior (M0.3's deferred metrics), and concrete permissions/retention settings — unchanged from the original roadmap, still deferred to their respective milestones' audit/measurement steps rather than assumed now.

**Next step, authorized once PR #42 merges: M1.0 only.** Harden the CLI/JSON contract through the full LID methodology (LLD → EARS → MAPS properties already registered → tests → code). M1.1 and all subsequent M1 work remain blocked until M1.0 passes its own acceptance gate — not a parallel start.

**Known limitations of this plan:** based on previously reviewed public MODOK design and selected implementation, plus project owner descriptions; the live Mac mini, current checkout, MAPS/LAPS sources, active subscriptions and runtime database have not been inspected. No source modifications, GitHub issues or PRs have been made by preparing this roadmap.

## References to confirm in M0

- `docs/controller-high-level-design.md` — the agreed Execution Controller plane architecture
- `docs/adr/` — the decision records produced by the M0 review (0001–0007 first round, 0008–0011 second round)
- `docs/controller-property-register.md` — critical invariants identified via MAPS
- MODOK: https://github.com/rocketmark/modok
- HLD: https://github.com/rocketmark/modok/blob/main/docs/high-level-design.md
- Quine models: https://github.com/rocketmark/modok/blob/main/src/modok/quine/models.py
- Ingestion pipeline design: https://github.com/rocketmark/modok/blob/main/docs/llds/ingestion-pipeline.md
- GitHub ingestion: https://github.com/rocketmark/modok/blob/main/src/modok/ingestion/github.py
- LID: https://github.com/jszmajda/lid
