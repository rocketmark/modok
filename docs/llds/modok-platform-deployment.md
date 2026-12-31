# MODOK Platform Deployment (M4D)

## Context and Design Philosophy

Before M4D, "getting MODOK running on a machine" meant following `docs/setup.md`'s manual bash steps for Quine and a local LLM backend, by hand, once per machine. M4D adds two more native services (PostgreSQL, LiteLLM) and needs this to be **repeatable and idempotent** — install/upgrade/rollback on a machine (the Mac mini) that may be in any state: nothing installed, everything installed and healthy, or some partial/broken state from a previous attempt. One unified installer covers all six components MODOK actually depends on to run end to end: MODOK's own Python environment, the controller's, Quine, oMLX, PostgreSQL, and LiteLLM.

**The one rule that governs every verb:** discover the real state of each component before acting on it. Never install something present, never restart something already healthy, never touch a component this installer didn't create.

## Component Discovery Matrix

For each of the six components, `modok-platform` determines exactly one of three states before any verb (other than `health`/`--plan`) takes any action:

| State | Meaning | `install` action | `start` action | `stop`/`upgrade` action |
|---|---|---|---|---|
| **absent** | Not installed at all (binary/package/venv missing) | Install it | N/A (install implies start where applicable) | N/A |
| **present + stopped** | Installed, not currently running | Leave installed, don't reinstall | Start it | N/A (nothing to stop) |
| **present + healthy** | Installed and running/importable | Leave entirely alone, report it | Leave alone, report it | Act only if MODOK-managed (see below) |

Detection per component (all read-only, no side effects):

- **MODOK** (`src/modok`): `.venv`/`uv` environment present and `python -c "import modok"` succeeds → healthy; directory present but import fails → stopped (needs `uv sync`); absent → absent.
- **Controller** (`controller/`): same pattern against `modok_controller`.
- **Quine**: `~/.modok/quine.jar` present + `~/.modok/quine.pid` holds a live PID that answers `http://127.0.0.1:8080` → healthy; jar present, nothing listening → stopped; jar absent → absent. (Reuses the files `docs/setup.md` already establishes — this installer never re-downloads a present jar.)
- **oMLX**: `omlx` binary on `PATH` + a process matching `omlx-server` found via `ps` → healthy; binary present, no process → stopped; binary absent → absent.
- **PostgreSQL**: `brew list --versions postgresql@17` resolves + `pg_isready` succeeds against the local socket → healthy; formula present, `pg_isready` fails → stopped; formula absent → absent. **Never assumed present** — the Mac mini may have none of this.
- **LiteLLM**: `pipx list` shows `litellm==1.112.9` (exact pin, not "any litellm") + a process matching `litellm` answering its configured port's `/health` → healthy; installed, nothing listening → stopped; not installed, or installed at the wrong pinned version → absent (a version mismatch is treated as absent, triggering a controlled reinstall at the pinned version, never a silent run against the wrong one).

## Ownership Classification

Independent of present/absent, every component is tagged at detection time:

- **MODOK-managed**: this installer (or `docs/setup.md`'s documented MODOK-specific steps) created it — Quine's `~/.modok/quine.jar` + launchd plist, oMLX if installed via this installer, LiteLLM always (it has no other reason to exist on this machine), and a PostgreSQL *role/database* created by this installer even when the PostgreSQL *server* itself is externally-managed.
- **Externally-managed**: a PostgreSQL server that predates MODOK and serves other databases too (common on a shared Mac mini), or any component manually installed/started outside this tooling.

`stop` and `upgrade` act **only** on MODOK-managed components. An externally-managed PostgreSQL server is never stopped or upgraded by `modok-platform` — only the MODOK-owned role/database/credentials inside it are. This is reported explicitly in `health` and `--plan` output so an operator always knows which of the six rows is "ours" vs "theirs."

**`start` is the one asymmetric exception**: starting an already-installed, currently-stopped externally-managed PostgreSQL server is permitted — MODOK can't reach its own database inside it otherwise, and bringing an existing service back up is far less consequential than stopping or upgrading it. The restriction is specifically on `stop`/`upgrade`, not on `start`.

## Commands

```
modok-platform install [--plan]
modok-platform start   [--plan]
modok-platform stop    [--plan]
modok-platform health
modok-platform upgrade [--plan]
modok-platform backup
modok-platform restore --from <backup-id>
modok-platform rollback
```

`--plan` is a dry run: runs the full discovery matrix and prints, per component, the state found and the exact action that would be taken — installs nothing, starts nothing, writes nothing. This is the mode used for the laptop pre-approval report (discovery + intended actions, no side effects) and the first command run against the Mac mini before any real action there.

Each verb other than `health`/`--plan` is itself idempotent at the per-component level: running `install` twice in a row produces identical discovery results the second time (everything now present+healthy) and takes zero actions beyond re-confirming that.

## Credential Provisioning

On first `install` where LiteLLM is absent:

1. Generate a master key (`openssl rand -hex 32`), write to `~/.modok/litellm/master.key`, `chmod 600`. Never regenerated if the file already exists — a second `install` run reuses it.
2. Start LiteLLM with that master key configured as its own admin credential.
3. Use the master key, once, to call LiteLLM's own key-management API and create: a team with a budget, and a **scoped virtual key** restricted to that team and to the single configured oMLX model route. Write the virtual key to `~/.modok/litellm/modok.key`, `chmod 600`.
4. MODOK's own gateway config (`~/.modok/config.toml`) references `~/.modok/litellm/modok.key` as the backend entry's `api_key` — **never** the master key. The gateway code has no code path that ever reads `master.key`.

A PostgreSQL password, if PostgreSQL itself is freshly installed by this tooling, is likewise generated once and stored at `~/.modok/postgres/litellm_db.pass`, `chmod 600`; if PostgreSQL is externally-managed, this installer only creates its own role/database inside it using a generated password with the same storage convention.

## Config Templates

- `litellm.config.yaml.template`: one `model_list` entry pointing at the existing oMLX endpoint, `general_settings.turn_off_message_logging: true`, no `router_settings.fallbacks`, no duplicated `model_name` across entries. `install.sh`/`health.sh` lint the *rendered* config (not just the template) for both conditions before starting LiteLLM — a template can't drift, but a hand-edited rendered file could, so the lint runs every time, not only at template-render time.
- `io.modok.litellm.plist.template`: launchd agent, parallel to `docs/setup.md`'s existing `io.modok.quine.plist` (same `KeepAlive`/log-redirection pattern).

## Pinned Versions and Their Validation

- `litellm==1.112.9` — the originally-considered `1.112.7` was found, before being committed to, inside the affected range of a December 2026 critical (CVSS 9.9) virtual-key-to-admin-takeover advisory; `1.112.9` is the fixed release on the same minor line (predates `1.114.0`'s breaking config changes). See `docs/adr/0012-litellm-optional-gateway-and-postgres-accounting.md`.
- `postgresql@17` (>=17.12) — 17.12 is itself the fixed release for the relevant December 2026 PostgreSQL CVEs (composite-value type confusion, PL/Tcl and portal-setup use-after-free) and is what's available via Homebrew at review time.
- **This is not a one-time check.** `upgrade.sh` re-runs a pinned-version advisory check (`pip-audit` against the installed LiteLLM version; the equivalent Homebrew/CVE check for PostgreSQL) every time it runs, and records the outcome and date in this file's own changelog section (below) — an upgrade that finds a newer security-fixed release available reports it; it does not silently auto-upgrade past the pin without being asked.

### Validation log

| Date | Component | Result |
|---|---|---|
| 2026-12-31 | litellm | `1.112.7` found vulnerable (GHSA, CVSS 9.9, virtual-key→admin); re-pinned to `1.112.9` before any install occurred. |
| 2026-12-31 | postgresql@17 | `17.12` (installed) already current for known December 2026 advisories; no action needed. |

## Resource Monitoring

Reuses `controller/src/modok_controller/memory_monitor.py`'s existing `VMStatSnapshot` (system-wide `vm_stat`, the only signal M4.6 found reliable for oMLX's Metal-resident memory) and `ProcessMemory` (`ps -o rss`, reliable for non-GPU-resident processes). PostgreSQL and LiteLLM are **not** GPU-resident, so `ps -o rss` is trustworthy for them — unlike oMLX. A new `modok-controller resource-report` command extends the existing benchmark report to also look up and report the PostgreSQL and LiteLLM process RSS by name, alongside the existing system-wide `vm_stat` totals and oMLX/Quine figures; `ops/modok-platform/health.sh` calls this command as part of its six-component report rather than re-implementing memory parsing in bash.

## Backup, Restore, Rollback

- `backup`: `pg_dump` of LiteLLM's database to `~/.modok/backups/litellm-<timestamp>.sql`, plus a copy of `~/.modok/litellm/*.key` (credentials) and the rendered config — everything needed to restore without re-provisioning.
- `restore --from <id>`: stops LiteLLM (if MODOK-managed), restores the dump via `psql`, restores the credential/config files, restarts.
- `rollback`: invoked automatically by `install`/`upgrade` on a failed step partway through — undoes only the steps that succeeded in the failed run (tracked via a step-log written before each action), never a blind restore-to-backup unless the operator explicitly asks for one. Existing Quine/oMLX state is never part of any MODOK-platform backup/restore/rollback operation — they are out of scope entirely, by the ownership rule above.

## Non-Destructive Handling of Pre-Existing Quine/oMLX State

`install`/`start`/`stop`/`upgrade` never write to `~/.modok/quine.*` or send any signal to an `omlx-server` process. Verified by test (`tests/test_modok_platform_deployment.py`): a fake pre-existing Quine jar/config and a fake `omlx-server` process footprint are hashed/PID-recorded before a full `install` run and compared byte-for-byte/PID-for-PID after.

## Local-Only Network Defaults

LiteLLM and PostgreSQL both bind `127.0.0.1` only in the rendered templates; no step in this installer opens a non-loopback listener. Exposing either beyond localhost is an explicit, separate, out-of-scope operator decision this milestone does not make for them.

## References

- `docs/adr/0012-litellm-optional-gateway-and-postgres-accounting.md` — the architecture decisions this installer implements.
- `docs/llds/llm-gateway.md` §"LiteLLM Backend & Accounting Correlation (M4D)" — the gateway side this installer's LiteLLM instance serves.
- `docs/setup.md` — existing Quine/oMLX manual steps, reused (not duplicated) by this installer's detection logic.
- `docs/modok-platform-runbook.md` — the Mac-mini-specific step-by-step procedure built on these commands.
