# MODOK Platform Runbook (M4D)

Companion to [`docs/llds/modok-platform-deployment.md`](llds/modok-platform-deployment.md) (design) and [`docs/adr/0012`](adr/0012-litellm-optional-gateway-and-postgres-accounting.md) (decisions). This runbook has two separate procedures — **do not conflate them**:

1. **Laptop dev-verification** — proves the installer and gateway logic work at all, on a dev machine that may already have oMLX/Quine/Postgres present from earlier M4/manual setup.
2. **Mac-mini deployment acceptance** — the actual target. PostgreSQL presence on the Mac mini is **not assumed**; this is the procedure to follow there, independent of whatever the laptop's discovery happened to find.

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
2. `./ops/modok-platform/modok-platform install` — real run. Installs only what discovery found absent; leaves anything already healthy alone.
3. `./ops/modok-platform/modok-platform start`
4. `./ops/modok-platform/modok-platform health` — confirm all six components report, each with its ownership tag.
5. Run a real worker call through the LiteLLm backend (`modok llm-complete --backend-name litellm --input-file ... --project-slug ... --ticket-id ... --run-id ... --retry-count 0`) and confirm:
   - the call succeeds;
   - `./ops/modok-platform/verify_no_message_logging.sh "$DATABASE_URL"` reports `OK`;
   - the spend row (via LiteLLM's own `/spend/logs` or admin UI) carries the five correlation identifiers.
6. Simulate a budget-check failure (stop Postgres, or point `cloud_admission_ceiling` at 0 in config) and confirm `complete()` raises `LLMBudgetUnavailableError` rather than making the call — this is `tests/test_llm_gateway.py`'s own coverage, re-confirmed live here.
7. `./ops/modok-platform/modok-platform install` a second time — confirm it reports every component already healthy and takes no action (idempotency).
8. `./ops/modok-platform/modok-platform backup`, then `./ops/modok-platform/modok-platform restore --from <id>` — confirm `health` reports the same states before and after.
9. `./ops/modok-platform/modok-platform stop` — confirm it stops only MODOK-managed components; an externally-managed Postgres (if present) is reported, not stopped.

Record real findings (hostname, actual output, any real bugs found) the same way M4.6's benchmark report did — this laptop's run is dev verification, not the acceptance gate itself.

---

## 2. Mac-mini deployment acceptance procedure

Run this on the Mac mini itself, from its own `git pull`-ed checkout of this repo (same pattern `docs/setup.md` already uses):

1. `./ops/modok-platform/modok-platform install --plan` — **do not assume PostgreSQL is present.** Read the discovery output; it will say `absent n/a` for postgres if nothing is there yet, exactly like a fresh laptop would.
2. Confirm Quine and oMLX show as `healthy modok-managed` (or `external`, if they predate this tooling's own install) in the plan output — these must never show as `absent` on the Mac mini; if they do, stop and investigate before proceeding, since this installer is explicitly built never to reinstall/restart existing deployments on its own initiative beyond what discovery calls for.
3. `./ops/modok-platform/modok-platform install`
4. `./ops/modok-platform/modok-platform start`
5. `./ops/modok-platform/modok-platform health`
6. Repeat steps 5–9 from the laptop procedure above, on the Mac mini.
7. Confirm network defaults: `curl http://127.0.0.1:4000/health/liveliness` succeeds from the Mac mini itself; confirm the same request from another host on the network does **not** succeed (local-only bind).

---

## 3. M4D acceptance checklist (overall gate)

- [ ] Installer is repeatable: a second `install` run is a no-op.
- [ ] Existing M4 test suite remains green (`pytest` at repo root and in `controller/`).
- [ ] Local inference succeeds through the LiteLLM backend.
- [ ] Accounting is persisted and carries real correlation identifiers.
- [ ] Message content is confirmed absent from the accounting store itself (`verify_no_message_logging.sh`, not just the config flag).
- [ ] A simulated gateway/accounting failure cannot result in an unauthorized cloud call (`LLMBudgetUnavailableError`, no call made).
- [ ] Pre-existing Quine/oMLX deployments are provably untouched.
- [ ] `PRODUCTION_EXECUTION_ENABLED` is still `False`; issue #45 is still open.
- [ ] No M5 work has begun.

---

## 4. Rollback / recovery

- A failed `install`/`upgrade` auto-rolls-back only the steps that run recorded as completed (`./ops/modok-platform/modok-platform rollback`), never a blind restore.
- A deliberate restore to a prior backup: `./ops/modok-platform/modok-platform restore --from <backup-id>` (list backups under `~/.modok/backups/`).
