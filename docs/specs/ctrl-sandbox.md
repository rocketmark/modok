# Controller: Sandboxed Execution Specs

Specs for `modok_controller.sandbox` and `modok_controller.capabilities.runners`.

LLD: `docs/llds/ctrl-sandbox.md`

**Platform note:** specs marked with a platform tag require macOS and are skipped (not failed) on any other platform; CI runs them on `macos-latest` specifically (see "Platform scope and CI implication" in the LLD) rather than only locally.

---

## Test Level Convention

- **[U]** — Unit test.
- **[macOS]** — requires real `sandbox-exec`; skipped elsewhere.

---

## Environment sanitization

- [x] **CTRL-SB-001** [U]: `run_sandboxed` shall pass only environment variables named in `ALLOWED_ENV_VARS` to the subprocess — a variable set in the calling process's environment but not in that allowlist (e.g. a fake secret) shall not be visible to the sandboxed command.

## Timeout and CPU limit

- [x] **CTRL-SB-002** [U]: `run_sandboxed` shall return `status="timeout"` when the command does not complete within `policy.timeout_seconds`, and shall not raise `subprocess.TimeoutExpired` to the caller.
- [x] **CTRL-SB-003** [macOS]: `run_sandboxed` shall terminate a command exceeding `policy.cpu_seconds` of CPU time, verified against a real busy-loop subprocess.

## Network denial

- [x] **CTRL-SB-004** [macOS]: `run_sandboxed` with `deny_network=True` (the default) shall cause a real outbound network connection attempted by the sandboxed command to fail, verified against a real socket connection that succeeds when run unsandboxed.

## Output bounding and redaction

- [x] **CTRL-SB-005** [U]: `run_sandboxed` shall truncate `stdout_excerpt`/`stderr_excerpt` to `policy.max_output_bytes` and apply `redaction.redact` before returning them.

## File-write confinement

- [x] **CTRL-SB-006** [macOS]: `run_sandboxed` shall permit the sandboxed command to write within `policy.cwd` and deny a write attempt to a path outside it, verified against a real write attempt to both locations.

## Platform scope

- [x] **CTRL-SB-007** [U]: `run_sandboxed` shall raise `SandboxUnavailableError`, never silently run unsandboxed, on any platform where `platform.system() != "Darwin"`.

## Command policy

- [x] **CTRL-SB-008** [U]: `run_approved_command(policy_name, cwd)` shall return `status="error"` for any `policy_name` not present in `APPROVED_COMMANDS`, without invoking any subprocess.
- [x] **CTRL-SB-009** [macOS]: `run_approved_command` shall actually execute the command registered for a known `policy_name` and return its real result.
- [x] **CTRL-SB-010** [U]: `register_into(registry)` shall register `run_approved_command` with `side_effect=SideEffect.WORKTREE_WRITE`.
