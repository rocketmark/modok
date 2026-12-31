# Controller: Worker Adapter Specs

Specs for `modok_controller.worker_adapter` (M4.2) and `modok_controller.patch_proposal` (M4.3).

LLD: `docs/llds/ctrl-worker-adapter.md`

---

## Test Level Convention

- **[U]** — Unit test, with `modok_call`/`write_input_file` injected as fakes (same DI convention as `ctrl-orchestrator.md`).

---

## Deterministic routing (M4.2)

- [x] **CTRL-ROUTE-001** [U]: `invoke_worker` shall call `modok llm-complete` with `--backend-name local-mlx-qwen` (`WORKER_BACKEND_NAME`) by default, regardless of the work packet's content.
- [x] **CTRL-ROUTE-002** [U]: `build_worker_messages(packet)` shall render the packet's objective, acceptance criteria, pinned base revision, allowed paths, every reference (excerpt when `status="resolved"`, otherwise its `reason`), and verification commands into the prompt, deterministically from the packet alone — no human assembles or edits the prompt at call time.
- [x] **CTRL-ROUTE-003** [U]: `invoke_worker` shall pass `--enable-thinking` or `--disable-thinking` to `modok llm-complete` according to its `enable_thinking` parameter, defaulting to `--disable-thinking` (`WORKER_ENABLE_THINKING = False`).
- [x] **CTRL-ROUTE-004** [U]: `invoke_worker` shall write the rendered messages to a file via `write_input_file` and pass that file's path as `--input-file`, never passing message content directly as a CLI argument.
- [x] **CTRL-ROUTE-005** [U]: `invoke_worker` shall return a `WorkerInvocation` carrying the raw, unvalidated response content, model, backend name, finish reason, and usage — performing no JSON parsing or schema validation itself.

## Structured patch proposal validation (M4.3)

- [x] **CTRL-PATCH-001** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when the response is not valid JSON, or is valid JSON but not a JSON object — with no bracket-scanning or other salvage attempt.
- [x] **CTRL-PATCH-002** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when any of `base_revision`, `completion_status`, `diff`, `explanation` is missing from the response object.
- [x] **CTRL-PATCH-003** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when `completion_status` is not one of `"complete"`, `"needs_more_context"`, `"blocked"`.
- [x] **CTRL-PATCH-004** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when `base_revision` does not exactly equal `packet.pinned_commit` — a stale or fabricated revision is rejected unconditionally, regardless of how plausible the accompanying diff looks.
- [x] **CTRL-PATCH-005** [U]: When `completion_status="complete"`, `parse_patch_proposal` shall extract every path touched by the diff (from its `---`/`+++` headers, excluding `/dev/null`) and raise `PatchProposalError` naming the offending path(s) when any touched path is not in `packet.allowed_paths`.
- [x] **CTRL-PATCH-006** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when `completion_status="complete"` and `diff` is empty or contains no recognizable diff header.
- [x] **CTRL-PATCH-007** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when `completion_status="needs_more_context"` and either `requested_path` is missing/empty or `diff` is non-empty.
- [x] **CTRL-PATCH-008** [U]: `parse_patch_proposal` shall raise `PatchProposalError` when `completion_status="blocked"` and `diff` is non-empty.
