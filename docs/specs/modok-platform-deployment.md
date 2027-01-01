# MODOK Platform Deployment Specs

Specs for `ops/modok-platform/` — the unified installer/lifecycle package covering MODOK, the controller, Quine, oMLX, and Bifrost. Five components (M4D-R; was six under M4D) — PostgreSQL and Docker are no longer platform dependencies: Bifrost's own embedded SQLite replaces Postgres, and its native binary replaces LiteLLM's container.

LLD: `docs/llds/modok-platform-deployment.md`

---

## Test Level Convention

See `docs/testing-standard.md` for full definitions.

- **[U]** — Unit/script test with mocked or fixture dependencies.
- **[C]** — Contract test against real local services (Bifrost, oMLX). Implies [U]; skips precisely when a required service is unreachable.

---

## Discovery Before Action

- [x] **DEPLOY-PLATFORM-001** [U]: For each of the five components, `modok-platform` shall determine its state (absent / present+stopped / present+healthy) before any verb other than `health`/`--plan` takes any action on it.
- [x] **DEPLOY-PLATFORM-002** [U]: `modok-platform install` shall never take an install action on a component found present+healthy or present+stopped; it shall report the component's existing state and leave it untouched.
- [ ] **DEPLOY-PLATFORM-003** [U]: `modok-platform start` shall never take a start action on a component found present+healthy; it shall report "already running" and leave it untouched.
- [ ] **DEPLOY-PLATFORM-004** [C]: Running `modok-platform install` twice in direct succession shall produce identical discovery results on the second run (every component now present+healthy) and shall take zero install/start actions on the second run. Live-verified manually during M4D-R dependency preflight/implementation (real binary download, real launchd service, real second `install` reporting "binary left alone"); not yet expressed as an automated [C] test.

---

## Dry Run

- [x] **DEPLOY-PLATFORM-005** [U]: `modok-platform install --plan` (and `start`/`upgrade --plan`) shall run full discovery and print the state and intended action for each of the five components, and shall make no filesystem write, no process start, no service installation, and no network call beyond the discovery checks themselves.

---

## Ownership Classification

- [ ] **DEPLOY-PLATFORM-006** [U]: Every component this platform depends on is MODOK-managed after M4D-R (no externally-managed PostgreSQL server to classify any more); `modok-platform stop` and `upgrade` shall never send a stop/upgrade action to a component classified `externally-managed`, should one exist in a future extension of this installer. The ownership-classification mechanism itself is retained (not removed) even though nothing currently exercises the `external` branch.
- [x] **DEPLOY-PLATFORM-007** [U]: `modok-platform health` shall report each of the five components' ownership classification (`MODOK-managed`/`externally-managed`) alongside its running state.

---

## Credential Provisioning

- [ ] **DEPLOY-PLATFORM-008** [U]: On first install, `modok-platform` shall generate a setup token and write it to `~/.modok/bifrost/setup.token` with file mode `0600`; a subsequent install run shall not regenerate it if the file already exists. Live-verified manually (real `ensure_setup_token` run, file mode confirmed); not yet an automated [U] test in `tests/test_modok_platform_deployment.py`.
- [ ] **DEPLOY-PLATFORM-009** [U]: `modok-platform` shall use the setup token only to create a scoped virtual key restricted to MODOK's configured provider/model route(s) and carrying `disable_content_logging: true`, written to `~/.modok/bifrost/modok.key` with file mode `0600`; the rendered MODOK gateway config shall reference only `modok.key`, never `setup.token`. Live-verified end to end during M4D-R implementation (real virtual key created, real `disable_content_logging` confirmed against a real `logs.db` row — see LLM-BIFROST-* in `docs/specs/llm-gateway.md`); not yet an automated [U] test here.

---

## Binary Verification (supersedes M4D's Config Validation / DEPLOY-PLATFORM-010)

- [ ] **DEPLOY-PLATFORM-010** [U]: Before running the Bifrost binary for the first time (or after a pinned-version change), `modok-platform` shall verify its SHA-256 against the vendor-published checksum and refuse to proceed if they do not match, never running an unverified binary. There is no YAML gateway config to lint any more (Bifrost's provider/governance config is API-driven, not a static rendered file) — the equivalent safety property ("never run something unverified") is checked against the binary itself instead. Live-verified manually (`ensure_bifrost_binary` tested against both a matching and a deliberately-mismatched checksum, real download); covered by `test_ensure_bifrost_binary_*` in `tests/test_modok_platform_deployment.py`, not yet tagged with this EARS ID in-code.

---

## Pinned Versions

- [x] **DEPLOY-PLATFORM-011** [U]: `modok-platform install`/`discover_bifrost` shall treat an already-installed Bifrost binary whose checksum does not exactly match the pinned version as "absent", performing a controlled re-download at the pinned version rather than running against the installed one.
- [ ] **DEPLOY-PLATFORM-012** [U]: `modok-platform upgrade` shall re-run a security-advisory check against the current pin for Bifrost every time it runs, and shall record the outcome and date rather than only checking once. `cmd_upgrade` currently re-downloads on checksum mismatch; the advisory-recheck-and-record half (matching M4D's own `modok-platform-deployment.md` validation log pattern) is not yet implemented.

---

## Non-Destructive to Existing Quine/oMLX

- [x] **DEPLOY-PLATFORM-013** [C]: Given a pre-existing `~/.modok/quine.jar`/`quine.conf` and a running `omlx-server` process before `modok-platform install` runs, both shall be byte-for-byte (files) and PID-for-PID (process) unchanged after the run completes.

---

## Network Defaults

- [ ] **DEPLOY-PLATFORM-014** [U]: Bifrost shall be started bound to `127.0.0.1` only (`-host` defaults to `localhost` per Bifrost's own flag default, confirmed during preflight); no command in this package shall configure or start it bound to a non-loopback address. PostgreSQL's equivalent requirement is moot after M4D-R (no PostgreSQL dependency remains).

---

## Backup and Restore

- [ ] **DEPLOY-PLATFORM-015** [C]: `modok-platform backup` followed by `modok-platform restore --from <id>` shall restore Bifrost's SQLite databases and credential/key files such that a post-restore `health` check reports the same component states as immediately before the backup. Live-verified manually during M4D-R implementation (`backup` confirmed to copy `*.db`/`*.token`/`*.key`); `restore`'s round-trip is not yet exercised by an automated [C] test.

---

## Rollback

- [ ] **DEPLOY-PLATFORM-016** [U]: When `install`/`upgrade` fails partway through, `modok-platform rollback` shall undo only the steps recorded as completed in that run's step log (`bifrost-binary`, `bifrost-setup-token`, `bifrost-plist`), and shall never perform a full restore-to-backup unless explicitly invoked separately.

---

## Multi-Host Inference Configuration (new in M4D-R)

- [x] **DEPLOY-PLATFORM-017** [U]: `modok-platform start` shall register one Bifrost provider per configured `[[llm.backends]]` entry in `~/.modok/config.toml` with `protocol="openai"` and `accounting` not `"litellm"`, using that entry's own `endpoint`/`model`/`api_key` — never a hostname or IP literal in this installer's own code — so that both the primary and secondary Mac minis' oMLX endpoints can be registered from the same installer without a code change.
- [x] **DEPLOY-PLATFORM-018** [U]: A Bifrost provider's `network_config.base_url` shall be rendered as the bare host root (the configured endpoint with any trailing `/v1` stripped) — live-verified during M4D-R preflight that a `/v1`-suffixed `base_url` produces a double `/v1/v1/...` upstream request and fails Bifrost's own model validation.
