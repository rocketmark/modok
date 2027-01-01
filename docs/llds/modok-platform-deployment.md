# MODOK Platform Deployment (M4D; reworked for Bifrost in M4D-R)

## Context and Design Philosophy

Before M4D, "getting MODOK running on a machine" meant following `docs/setup.md`'s manual bash steps for Quine and a local LLM backend, by hand, once per machine. M4D added a unified gateway (LiteLLM) with PostgreSQL-backed accounting, each discovered/installed/started idempotently alongside MODOK's own Python environment, the controller's, Quine, and oMLX — six components. M4D-R replaces LiteLLM+PostgreSQL+Docker (ADR-0013's container workaround for a real LiteLLM/Prisma packaging defect) with [Bifrost](https://github.com/maximhq/bifrost) — a genuinely native Go binary with its own embedded SQLite persistence — per ADR-0014. **The platform now has five components, not six**, and no container runtime dependency at all.

**The one rule that governs every verb, unchanged from M4D:** discover the real state of each component before acting on it. Never install something present, never restart something already healthy, never touch a component this installer didn't create.

## Component Discovery Matrix

For each of the five components, `modok-platform` determines exactly one of three states before any verb (other than `health`/`--plan`) takes any action:

| State | Meaning | `install` action | `start` action | `stop`/`upgrade` action |
|---|---|---|---|---|
| **absent** | Not installed at all (binary/venv missing) | Install it | N/A (install implies start where applicable) | N/A |
| **present + stopped** | Installed, not currently running | Leave installed, don't reinstall | Start it | N/A (nothing to stop) |
| **present + healthy** | Installed and running/importable | Leave entirely alone, report it | Leave alone, report it | Act only if MODOK-managed (see below) |

Detection per component (all read-only, no side effects):

- **MODOK** (`src/modok`): `.venv`/`uv` environment present and `python -c "import modok"` succeeds → healthy; directory present but import fails → stopped (needs `uv sync`); absent → absent.
- **Controller** (`controller/`): same pattern against `modok_controller`.
- **Quine**: `~/.modok/quine.jar` present + `~/.modok/quine.pid` holds a live PID that answers `http://127.0.0.1:8080` → healthy; jar present, nothing listening → stopped; jar absent → absent. (Reuses the files `docs/setup.md` already establishes — this installer never re-downloads a present jar.)
- **oMLX**: `omlx` binary on `PATH` + a process matching `omlx-server` found via `ps` → healthy; binary present, no process → stopped; binary absent → absent.
- **Bifrost** (M4D-R): `~/.modok/bifrost/bifrost-http` present, executable, **and its SHA-256 matches the pinned version's published checksum** + a process matching `bifrost-http` found via `pgrep` + something answers `http://127.0.0.1:$MODOK_BIFROST_PORT/` → healthy; binary present with the right checksum, nothing answering → stopped; binary absent, **or present with the wrong checksum** → absent (a checksum mismatch is treated exactly like M4D's LiteLLM image-tag mismatch — a controlled re-download at the pin, never a silent run against the wrong binary).

PostgreSQL and Docker discovery are removed entirely — neither is a dependency of this platform any more.

## Ownership Classification

Every component installed by this platform is **MODOK-managed** — there is no longer an externally-managed component possible by construction (PostgreSQL was the one component under M4D that could be externally-managed; it's gone). The ownership-classification mechanism itself (the second column `health`/`--plan` print) is retained unchanged in the code, since a future component could reintroduce the externally-managed case, but nothing currently exercises that branch.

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

Unchanged from M4D in shape and intent; see `docs/modok-platform-runbook.md` for the step-by-step procedure.

## Binary Download and Verification (supersedes M4D's Credential/Config rendering for LiteLLM)

Bifrost ships no package manager artifact this installer trusts unverified — the native binary is downloaded directly from the vendor's own CDN (`https://downloads.getmaxim.ai/bifrost/<version>/darwin/arm64/bifrost-http`) and its SHA-256 is checked against the vendor-published `.sha256` sidecar **before** the binary is ever marked executable or run. This is a deliberate strengthening over the convenience `npx -y @maximhq/bifrost` wrapper, which performs no such check (confirmed by reading its `bin.js` during M4D-R dependency preflight, issue #54) — the installer does the verification that wrapper skips, rather than delegating trust to it.

Both Mac minis and this dev laptop are Apple Silicon; **darwin/arm64 is the only platform this installer supports.** A different platform/arch is a deliberate, explicit unsupported-platform error (`ensure_bifrost_binary` refuses and explains why), never a silent wrong-binary download.

## Credential Provisioning (supersedes M4D's LiteLLM master-key/scoped-key design)

On first `install`/`start` where Bifrost is absent or not yet provisioned:

1. Generate a setup token (`openssl rand -hex 32`), write to `~/.modok/bifrost/setup.token`, `chmod 600`. Never regenerated if the file already exists — a second `install`/`start` run reuses it. This is the direct analog of M4D's LiteLLM master key: used only to bootstrap Bifrost's own governance objects, never placed in MODOK's own gateway config, never read by `src/modok/llm/gateway.py`.
2. Start Bifrost with that token set via the `BIFROST_SETUP_TOKEN` environment variable (the launchd plist's `EnvironmentVariables` dict, not a command-line flag — live-confirmed this is the mechanism Bifrost's own `-help` output and its admin-API 403 error message both point to).
3. Register one custom OpenAI-compatible provider per configured `[[llm.backends]]` entry in `~/.modok/config.toml` (`protocol="openai"`, `accounting` not `"litellm"`) — **never a hardcoded hostname/IP in this installer's own code**; both Mac minis' oMLX endpoints register the same way, from the same code, driven entirely by what the operator has configured on that machine. Each provider's `network_config.base_url` is the configured endpoint with any trailing `/v1` stripped (live-verified: Bifrost's OpenAI-compatible client appends the version path itself; a `/v1`-suffixed `base_url` produces a broken double `/v1/v1/...` upstream request).
4. Mint (once) a **scoped virtual key** via Bifrost's own governance API (`POST /api/governance/virtual-keys`), restricted to the registered provider(s)/model(s) via `provider_configs`, carrying `disable_content_logging: true`, and carrying a real budget in the same call's top-level `budgets` array (`max_limit`/`reset_duration` — Bifrost's docs explicitly name the singular `budget`/`budget_id` fields as removed; this was a real gap found and closed during M4D-R implementation, not assumed from a first guess). Write the key to `~/.modok/bifrost/modok.key`, `chmod 600`.
5. MODOK's own gateway config (`~/.modok/config.toml`) references `~/.modok/bifrost/modok.key` as the accounted backend entry's `api_key` — **never** the setup token. The gateway code has no code path that ever reads `setup.token`.

## Native Service, launchd-Managed (supersedes M4D's Docker container lifecycle)

Bifrost runs as a native launchd agent, `io.modok.bifrost.plist`, parallel to Quine's existing `io.modok.quine.plist` pattern (`docs/setup.md`) — `RunAtLoad`/`KeepAlive`/log-redirection, the same shape. There is no container to pull, start, or stop; `cmd_start`/`cmd_stop` call `launchctl load`/`unload` against the rendered plist. The plist's path is overridable via `MODOK_BIFROST_PLIST_PATH` (default: the real per-user `~/Library/LaunchAgents/io.modok.bifrost.plist`) — a real finding from manual verification: an un-overridden path would have every test run write into this developer's actual `LaunchAgents` directory, exactly the kind of real-machine side effect this platform's own discovery-before-action discipline exists to prevent outside of an explicit, approved install.

**Default port:** `8090` (`MODOK_BIFROST_PORT` overridable). Bifrost's own documented default, `8080`, is the same port Quine already uses on this platform — defaulting there too would be a real, silent collision on every machine running both, found by inspection before this installer was ever run against a real Quine instance, not after a real clash.

## Resource Monitoring

Unchanged from M4D in spirit — `ps -o rss` is trustworthy for Bifrost (not GPU-resident, unlike oMLX). `modok-controller resource-report`'s extension to look up Bifrost's own process RSS by name, alongside oMLX/Quine, is carried forward as a follow-up to this LLD, not yet re-pointed from `litellm`/`postgres` process names to `bifrost-http`.

## Backup, Restore, Rollback

- `backup`: copies Bifrost's SQLite databases (`config.db`, `logs.db`, and their `-wal`/`-shm` siblings if present) plus `~/.modok/bifrost/*.token` and `*.key` (credentials) to `~/.modok/backups/bifrost-<timestamp>/` — everything needed to restore without re-provisioning. Simpler than M4D's `pg_dump`-based backup: a file copy is sufficient for SQLite, no database-server-specific dump/restore tooling required.
- `restore --from <id>`: unloads the launchd agent (if MODOK-managed), restores the database/credential files via copy, reloads.
- `rollback`: invoked automatically by `install`/`upgrade` on a failed step partway through — undoes only the steps that succeeded in the failed run (tracked via a step-log written before each action: `bifrost-binary`, `bifrost-setup-token`, `bifrost-plist`), never a blind restore-to-backup unless the operator explicitly asks for one. Existing Quine/oMLX state is never part of any MODOK-platform backup/restore/rollback operation — they are out of scope entirely, unchanged from M4D.

## Non-Destructive Handling of Pre-Existing Quine/oMLX State

Unchanged from M4D: `install`/`start`/`stop`/`upgrade` never write to `~/.modok/quine.*` or send any signal to an `omlx-server` process. Verified by test (`tests/test_modok_platform_deployment.py`).

## Local-Only Network Defaults

Bifrost binds `127.0.0.1` only by default (`-host localhost`, Bifrost's own documented flag default, confirmed during preflight); no step in this installer opens a non-loopback listener. PostgreSQL's equivalent requirement from M4D is moot — there is no PostgreSQL dependency left to configure.

## Multi-Host Inference (new in M4D-R)

The primary Mac mini (M4 Pro, 24 GB) and the secondary inference machine (48 GB) are both configured as Bifrost providers from the same `ensure_providers` code path, driven by however many `[[llm.backends]]` entries the operator has configured in `~/.modok/config.toml` on that machine — one provider per entry, named `omlx-<backend-name>`. Nothing in this installer's own source contains either machine's hostname or IP address. This is new capability relative to M4D (which only ever addressed the one, single-machine oMLX instance LiteLLM was configured against); it does not introduce distributed inference, model sharding, or scheduling logic — each provider is still a single, independently-addressed endpoint, and MODOK's own gateway (`src/modok/llm/gateway.py`) still selects a specific backend by name deterministically (ADR-0011), never across machines automatically.

## References

- `docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md` — the architecture decisions this installer implements (supersedes `docs/adr/0012`/`0013`).
- `docs/llds/llm-gateway.md` §"Bifrost Backend & Accounting Correlation (M4D-R)" — the gateway side this installer's Bifrost instance serves.
- `docs/setup.md` — existing Quine/oMLX manual steps, reused (not duplicated) by this installer's detection logic.
- `docs/modok-platform-runbook.md` — the Mac-mini-specific step-by-step procedure built on these commands.
