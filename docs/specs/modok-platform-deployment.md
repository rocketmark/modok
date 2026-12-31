# MODOK Platform Deployment Specs

Specs for `ops/modok-platform/` — the unified installer/lifecycle package covering MODOK, the controller, Quine, oMLX, PostgreSQL, and LiteLLM.

LLD: `docs/llds/modok-platform-deployment.md`

---

## Test Level Convention

See `docs/testing-standard.md` for full definitions.

- **[U]** — Unit/script test with mocked or fixture dependencies.
- **[C]** — Contract test against real local services (PostgreSQL, LiteLLM). Implies [U]; skips precisely when a required service is unreachable.

---

## Discovery Before Action

- [ ] **DEPLOY-PLATFORM-001** [U]: For each of the six components, `modok-platform` shall determine its state (absent / present+stopped / present+healthy) before any verb other than `health`/`--plan` takes any action on it.
- [ ] **DEPLOY-PLATFORM-002** [U]: `modok-platform install` shall never take an install action on a component found present+healthy or present+stopped; it shall report the component's existing state and leave it untouched.
- [ ] **DEPLOY-PLATFORM-003** [U]: `modok-platform start` shall never take a start action on a component found present+healthy; it shall report "already running" and leave it untouched.
- [ ] **DEPLOY-PLATFORM-004** [C]: Running `modok-platform install` twice in direct succession shall produce identical discovery results on the second run (every component now present+healthy) and shall take zero install/start actions on the second run.

---

## Dry Run

- [ ] **DEPLOY-PLATFORM-005** [U]: `modok-platform install --plan` (and `start`/`upgrade --plan`) shall run full discovery and print the state and intended action for each of the six components, and shall make no filesystem write, no process start, no service installation, and no network call beyond the discovery checks themselves.

---

## Ownership Classification

- [ ] **DEPLOY-PLATFORM-006** [U]: A PostgreSQL server not created by this installer shall be classified `externally-managed`; `modok-platform stop` and `upgrade` shall never send a stop/upgrade action to an externally-managed component, regardless of whether MODOK owns a role/database inside it.
- [ ] **DEPLOY-PLATFORM-007** [U]: `modok-platform health` shall report each of the six components' ownership classification (`MODOK-managed`/`externally-managed`) alongside its running state.

---

## Credential Provisioning

- [ ] **DEPLOY-PLATFORM-008** [U]: On first install, `modok-platform` shall generate a master key and write it to `~/.modok/litellm/master.key` with file mode `0600`; a subsequent install run shall not regenerate it if the file already exists.
- [ ] **DEPLOY-PLATFORM-009** [U]: `modok-platform` shall use the master key only to create a scoped virtual key restricted to MODOK's team/budget and model route, written to `~/.modok/litellm/modok.key` with file mode `0600`; the rendered MODOK gateway config shall reference only `modok.key`, never `master.key`.

---

## Config Validation

- [ ] **DEPLOY-PLATFORM-010** [U]: Before starting LiteLLM, `modok-platform` shall lint the rendered `litellm.config.yaml` and refuse to start if it contains a `fallbacks` block or more than one deployment sharing a `model_name`.

---

## Pinned Versions

- [ ] **DEPLOY-PLATFORM-011** [U]: `modok-platform install` shall refuse to proceed if an already-installed LiteLLM's reported version does not exactly match the pinned version, treating the mismatch as "absent" and performing a controlled reinstall at the pinned version rather than running against the installed one.
- [ ] **DEPLOY-PLATFORM-012** [U]: `modok-platform upgrade` shall re-run a security-advisory check against the current pin for both LiteLLM and PostgreSQL every time it runs, and shall record the outcome and date rather than only checking once.

---

## Non-Destructive to Existing Quine/oMLX

- [ ] **DEPLOY-PLATFORM-013** [C]: Given a pre-existing `~/.modok/quine.jar`/`quine.conf` and a running `omlx-server` process before `modok-platform install` runs, both shall be byte-for-byte (files) and PID-for-PID (process) unchanged after the run completes.

---

## Network Defaults

- [ ] **DEPLOY-PLATFORM-014** [U]: The rendered LiteLLM and PostgreSQL configuration shall bind `127.0.0.1` only; no command in this package shall configure or start either service bound to a non-loopback address.

---

## Backup and Restore

- [ ] **DEPLOY-PLATFORM-015** [C]: `modok-platform backup` followed by `modok-platform restore --from <id>` shall restore LiteLLM's accounting data and credential files such that a post-restore `health` check reports the same component states as immediately before the backup.

---

## Rollback

- [ ] **DEPLOY-PLATFORM-016** [U]: When `install`/`upgrade` fails partway through, `modok-platform rollback` shall undo only the steps recorded as completed in that run's step log, and shall never perform a full restore-to-backup unless explicitly invoked separately.
