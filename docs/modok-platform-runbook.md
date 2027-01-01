# MODOK Platform Runbook (M4D; reworked for Bifrost in M4D-R)

Companion to [`docs/llds/modok-platform-deployment.md`](llds/modok-platform-deployment.md) (design) and [`docs/adr/0014`](adr/0014-bifrost-native-gateway-supersedes-litellm.md) (decisions, superseding `docs/adr/0012`/`0013`). This runbook has three separate procedures — **do not conflate them**:

1. **Laptop dev-verification** — proves the installer and gateway logic work at all, on a dev machine that may already have oMLX/Quine present from earlier M4/manual setup (and may still have LiteLLM/PostgreSQL/Docker left over from M4D, pending separate operator-authorized removal per M4D-R.9).
2. **Primary Mac mini deployment acceptance** (M4 Pro, 24 GB) — the main MODOK/controller/Quine/oMLX host.
3. **Secondary inference machine** (48 GB) — runs oMLX only; registered as an additional Bifrost provider from the primary machine's (or its own) `~/.modok/config.toml`, never hardcoded by hostname/IP anywhere in this installer.

All commands below are `ops/modok-platform/modok-platform <verb>`, run from the repo root.

**Prerequisite:** a modern bash (>=4). macOS ships `/bin/bash` 3.2 (frozen there since 2006) and `#!/usr/bin/env bash` can resolve to it if Homebrew's bin isn't first on PATH — the installer detects this and re-execs under a capable bash if it can find one, but only if one exists on the machine at all. `brew install bash` once per machine before first use.

---

## 0. Before touching any machine

```
./ops/modok-platform/modok-platform install --plan
```

This is a pure dry run — discovery only, no filesystem write, no process start, no install. Read its output before running anything else. **On the laptop specifically: this output is what gets reported to the user for explicit approval before the real `install` runs** — per this milestone's standing instruction, a persistent-service install on the dev laptop is never run without that approval step.

---

## 1. Laptop dev-verification procedure

1. `./ops/modok-platform/modok-platform install --plan` — review, get explicit approval.
2. `./ops/modok-platform/modok-platform install` — real run. Downloads and checksum-verifies the pinned Bifrost binary only if absent or mismatched; leaves anything already healthy alone.
3. `./ops/modok-platform/modok-platform start`
4. `./ops/modok-platform/modok-platform health` — confirm all five components report, each with its ownership tag.
5. Run a real worker call through the Bifrost backend (`modok llm-complete --backend-name <bifrost-accounted-name> --input-file ... --project-slug ... --ticket-id ... --run-id ... --retry-count 0`) and confirm:
   - the call succeeds;
   - `./ops/modok-platform/verify_no_content_logging.sh ~/.modok/bifrost/logs.db` reports `OK`;
   - the log row (queryable directly via `sqlite3 ~/.modok/bifrost/logs.db`) carries `agent_correlation_id`/`session_id` matching the correlation identifiers passed.
6. Simulate a budget-check failure (stop Bifrost, or point `cloud_admission_ceiling` at 0 in config) and confirm `complete()` raises `LLMBudgetUnavailableError` rather than making the call — this is `tests/test_llm_gateway.py`'s own coverage, re-confirmed live here.
7. `./ops/modok-platform/modok-platform install` a second time — confirm it reports the binary already present/healthy and takes no redundant action (idempotency).
8. `./ops/modok-platform/modok-platform backup`, then `./ops/modok-platform/modok-platform restore --from <id>` — confirm `health` reports the same states before and after.
9. `./ops/modok-platform/modok-platform stop` — confirm Bifrost stops cleanly via `launchctl unload`.

Record real findings (hostname, actual output, any real bugs found) the same way M4D's own verification did — this laptop's run is dev verification, not the acceptance gate itself.

---

## 2. Primary Mac mini deployment acceptance procedure

Run this on the primary Mac mini itself, from its own `git pull`-ed checkout of this repo (same pattern `docs/setup.md` already uses):

1. `./ops/modok-platform/modok-platform install --plan`
2. Confirm Quine and oMLX show as `healthy modok-managed` (or `external`, if they predate this tooling's own install) in the plan output — these must never show as `absent` on the Mac mini; if they do, stop and investigate before proceeding, since this installer is explicitly built never to reinstall/restart existing deployments on its own initiative beyond what discovery calls for.
3. `./ops/modok-platform/modok-platform install`
4. `./ops/modok-platform/modok-platform start`
5. `./ops/modok-platform/modok-platform health`
6. Repeat steps 5–9 from the laptop procedure above, on the Mac mini.
7. Confirm network defaults: `curl http://127.0.0.1:8090/` succeeds from the Mac mini itself; confirm the same request from another host on the network does **not** succeed (local-only bind, Bifrost's own `-host localhost` default).

---

## 3. Secondary inference machine procedure (new in M4D-R)

The secondary machine (48 GB unified memory) runs oMLX only — it does not need MODOK, the controller, Quine, or Bifrost itself installed on it. Steps:

1. Install and start oMLX on the secondary machine per `docs/setup.md`'s existing oMLX steps (unchanged by M4D-R).
2. On whichever machine runs Bifrost (the primary Mac mini, normally), add a second `[[llm.backends]]` entry to `~/.modok/config.toml` pointing at the secondary machine's oMLX endpoint (its real LAN hostname/IP — an operator-supplied config value, never hardcoded in this installer).
3. Re-run `./ops/modok-platform/modok-platform start` on the Bifrost host — `ensure_providers` registers the new entry as an additional Bifrost provider (`omlx-<backend-name>`) without touching the existing one.
4. Confirm via `modok llm-complete --backend-name <the-new-entry's-name> ...` that a real call reaches the secondary machine.

This is configuration-only multi-host support — no distributed inference, model sharding, or scheduling logic. MODOK's own gateway still selects one specific, named backend deterministically per call (ADR-0011); it never spreads a single call across machines.

---

## 4. M4D-R acceptance checklist (overall gate)

- [ ] Installer is repeatable: a second `install` run is a no-op.
- [ ] Existing M4/M4D test suite remains green (`pytest` at repo root and in `controller/`).
- [ ] Local inference succeeds through the Bifrost backend.
- [ ] Accounting is persisted (SQLite) and carries real correlation identifiers.
- [ ] Message content is confirmed absent from the accounting store itself (`verify_no_content_logging.sh`, not just the config/flag intent).
- [ ] A simulated gateway/accounting failure cannot result in an unauthorized cloud call (`LLMBudgetUnavailableError`, no call made).
- [ ] No automatic model substitution (no `fallbacks` body field ever sent).
- [ ] Pre-existing Quine/oMLX deployments are provably untouched.
- [ ] No Docker Desktop or PostgreSQL process required for the gateway path.
- [ ] Configurable remote inference endpoints (both Mac minis) confirmed.
- [ ] `PRODUCTION_EXECUTION_ENABLED` is still `False`; issue #45 is still open.
- [ ] No M5 work has begun.
- [ ] LiteLLM/Docker/PostgreSQL removed from supported deployment dependencies (M4D-R.9, only after the above is confirmed — separate operator authorization required for removing anything already installed on a real machine).

---

## 5. Rollback / recovery

- A failed `install`/`upgrade` auto-rolls-back only the steps that run recorded as completed (`./ops/modok-platform/modok-platform rollback`), never a blind restore.
- A deliberate restore to a prior backup: `./ops/modok-platform/modok-platform restore --from <backup-id>` (list backups under `~/.modok/backups/`).
