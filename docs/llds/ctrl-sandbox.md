# Controller: Sandboxed Execution (M2.4)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M2.4: "isolate processes, sanitize environment, deny secrets and unnecessary network, enforce time/output/resource limits, and use explicit command policies."*

## Context and Design Philosophy

Repository test/lint/build scripts are untrusted execution inputs — the repository's own `pytest.ini`, `Makefile`, or `package.json` script is not something the controller wrote or reviewed. This module is where that gets taken seriously, with real, empirically-verified isolation, not just an intention.

**Every guarantee below was verified directly against this machine before writing any implementation code** — not assumed from documentation, because macOS's sandboxing primitives are not uniformly reliable and a wrong assumption here would be a real safety gap, not a cosmetic one:

- **Network denial** (`sandbox-exec` / Seatbelt, `(deny network*)`): verified — a real outbound TCP connection that succeeds unsandboxed fails with `PermissionError: Operation not permitted` under the profile.
- **CPU time limit** (`resource.RLIMIT_CPU` via `preexec_fn`): verified — a busy-loop subprocess is killed by `SIGXCPU` at the configured limit.
- **Memory limit** (`resource.RLIMIT_AS`): attempted and **found unreliable on macOS** — setting it in `preexec_fn` makes `subprocess.Popen` itself raise before the child even execs, rather than throttling the child's allocations. **Not implemented.** Documented here as a verified-absent guarantee, not silently skipped without explanation.
- **Basic file I/O inside the sandbox** (`/dev/null`, `/dev/urandom`, running `git`/`python3`): verified working with the profile below — an earlier, naively-restrictive draft profile broke `git status` outright (`could not open '/dev/null'`) before these allowances were added.

## Module Layout

```
controller/src/modok_controller/sandbox.py
    ALLOWED_ENV_VARS, SandboxPolicy, SandboxUnavailableError
    run_sandboxed(policy: SandboxPolicy) -> CapabilityResult

controller/src/modok_controller/capabilities/runners.py
    APPROVED_COMMANDS: dict[str, tuple[str, ...]]   # static -- never built from input
    UnapprovedCommandError
    run_approved_command(policy_name, cwd, ...) -> CapabilityResult
    register_into(registry) -> None
```

### The Seatbelt profile (verified, see above)

```
(version 1)
(deny default)
(allow process-exec)
(allow process-fork)
(allow file-read*)
(allow file-write* (subpath "<cwd>"))
(allow file-read* file-write* (literal "/dev/null"))
(allow file-read* (literal "/dev/urandom"))
(allow sysctl-read)
(allow mach-lookup)
(allow signal (target self))
(deny network*)
```

`<cwd>` is the one directory the sandboxed command may write to — ordinarily an M2.3 worktree, confining writes exactly where M2.3's "bounded writes" requirement expects them.

### Environment sanitization — allowlist, not denylist

```python
ALLOWED_ENV_VARS = frozenset({"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ"})
```

An **allowlist**, not a denylist of known-secret names. This is the actual security boundary M2.5's redaction module explicitly defers to: no credential, known or future, is ever handed to a sandboxed subprocess unless someone deliberately adds its name to this frozenset — there is no way for a new secret env var introduced elsewhere in the system to leak through by default.

### Command policy — static dict, never a built string

```python
APPROVED_COMMANDS: dict[str, tuple[str, ...]] = {
    "pytest": ("python3", "-m", "pytest", "-q"),
    "ruff": ("ruff", "check", "."),
}
```

`run_approved_command(policy_name, cwd)` looks `policy_name` up in this dict; an unrecognized name returns an error result — it is never concatenated into anything resembling a command, so even a fully attacker-controlled `policy_name` string can only ever select among pre-approved commands or fail, never execute arbitrary content.

## Platform scope and CI implication

`run_sandboxed` raises `SandboxUnavailableError` on any non-macOS platform rather than silently running unsandboxed — this project's only current deployment target is the Mac mini (ADR-0006), and a future Linux port would need its own backend (namespaces/seccomp/firejail), not a silent fallback to "no sandbox." **A real, previously-undiscovered gap found while writing this module:** the existing CI workflow (`.github/workflows/test.yml`) never installs or tests the `controller/` package at all — it only runs `src/modok`'s suite. Fixed alongside this module by adding a second CI job that runs `controller/`'s suite on `macos-latest` specifically, so these platform-specific tests are continuously exercised for real rather than only ever run locally once.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Network denial mechanism | `sandbox-exec` (Seatbelt) | A separate network namespace / firewall rule | Seatbelt is the one mechanism available on macOS without extra tooling, and was directly verified to work; Apple's own deprecation notices are about it being undocumented for new feature development, not about it not working. |
| Memory limiting | Not implemented | Fake a limit, or document a number that isn't actually enforced | Claiming a memory cap that doesn't actually throttle anything would be worse than no claim at all — found this out by testing, not by assumption, and chose to say so rather than paper over it. |
| Env sanitization | Allowlist | Denylist of known secret var names | A denylist only protects against secrets *already known about*; an allowlist protects against every secret that will ever exist, including ones that don't yet. |
| Command selection | Static dict keyed by a name | Accept a raw command list/string per call | A raw command accepted per-call would just move the "no arbitrary commands from untrusted input" problem one layer up instead of closing it — the whole point of M2.1's capability contract is that this never happens anywhere in the system. |

## References

- `docs/llds/ctrl-capability.md`, `docs/llds/ctrl-redaction.md`, `docs/llds/ctrl-worktree.md`
- `docs/adr/0006-resource-governance.md`
- `docs/controller-property-register.md` — CTRL-PROP-011, 013, 014
