# Controller: Read-Only Capabilities (M2.2)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M2.2: "repository identity and revision, Git diff/history, file/anchor lookup, LID arrow resolution, existing Quine retrieval, and bounded text search. Reuse current functions and CLI where suitable."*

## Context and Design Philosophy

Seven capabilities, each a typed function registered against `capability.CapabilityRegistry` (M2.1), each `SideEffect.NONE`. Two distinct implementation strategies, chosen per capability based on what already exists:

- **Git metadata** (identity, diff, log) and **local file/text access** (file lookup, bounded search) are implemented directly via the local `git` binary and the filesystem — these are read-only operations against a trusted-by-construction tool (`git` itself, not an arbitrary repository script) and don't need M2.4's sandboxing.
- **LID arrow resolution and Quine retrieval reuse the existing `modok_cli` CLI/JSON boundary** (`modok recall --project <slug> --feature <slug> --json`, `modok retrieve --project <slug> --ticket <id>`) — per ADR-0002, the controller never gets a second, duplicate path to the diagnostic plane's data. This is the literal "reuse current functions and CLI where suitable" the Evolution Plan names.

All file/text access within a repository is routed through `path_safety.resolve_within` — no capability here can be handed a path that escapes the repository root it was given.

## Module Layout

```
controller/src/modok_controller/capabilities/read_only.py
    repo_identity(repo_path) -> CapabilityResult            # data: {sha, branch, remote_url}
    git_diff(repo_path, base_sha, head_sha) -> CapabilityResult
    git_log(repo_path, since_sha=None, max_commits=100) -> CapabilityResult   # data: {commits: [...]}
    read_file(repo_path, relative_path, max_bytes=100_000) -> CapabilityResult
    text_search(repo_path, pattern, max_results=50) -> CapabilityResult      # data: {matches: [...]}
    lid_recall(project_slug, feature_slug=None, module_slug=None, *, modok_call=call_modok_json) -> CapabilityResult
    quine_retrieve(project_slug, ticket_id, *, modok_call=call_modok_json) -> CapabilityResult
    register_into(registry: CapabilityRegistry) -> None
```

## Key decisions

**`text_search` never shells out to `grep`.** The search pattern could, in a later milestone, originate from a model's suggestion of what to look for — even though M2 has no model calls, this capability's own contract should not assume its caller is always trusted input. It uses Python's `re` module directly against file contents read in-process; there is no shell invocation at all, so there is no command-injection surface regardless of what the pattern string contains (CTRL-PROP-011). Bounded by `max_results` and a fixed per-file size cap, and skips `.git/` and common binary extensions.

**`git_diff`/`git_log`/`repo_identity` invoke the real `git` binary** (`subprocess.run(["git", "-C", str(repo_path), ...], capture_output=True, text=True)`, never `shell=True`, never a single interpolated string) — tested against real throwaway git repositories created in `tmp_path`, not mocked, since this is fully achievable locally and a mock would mean never actually testing the exact argument construction against real git.

**`lid_recall`/`quine_retrieve` return the CLI's JSON payload directly as `CapabilityResult.data`** (after `modok_cli.call_modok_json` has already validated `schema_version` — ADR-0002) rather than re-parsing or restructuring it — one less place for the shape to drift from what the CLI actually emits.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Text search implementation | Python `re`, in-process | Shell out to `grep -r` | Even though the pattern is controller-supplied today, not model-supplied, building the capability so a shell is never in the loop at all removes the question entirely rather than relying on "it's trusted for now." |
| Git invocation | Direct `git` subprocess calls, not sandboxed | Route through M2.4's `sandbox.run_sandboxed` | `git` itself is a trusted, controller-invoked binary with fixed, typed arguments — it is not the untrusted "repository script" M2.4's sandboxing exists for. Sandboxing it would add real overhead (the `sandbox-exec` wrapper, environment stripping) for a tool that was never the threat model's target. |
| Quine/LID access | Only through `modok_cli` (CLI/JSON) | A direct Quine client in the controller | ADR-0001/0002 — never a second path to the diagnostic plane's data. |

## References

- `docs/llds/ctrl-capability.md`, `docs/llds/ctrl-path-safety.md`, `docs/llds/ctrl-modok-cli-boundary.md`
- `docs/controller-property-register.md` — CTRL-PROP-011, 012
