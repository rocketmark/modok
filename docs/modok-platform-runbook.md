# MODOK Platform Runbook (M4D; reworked for Bifrost in M4D-R)

Companion to [`docs/llds/modok-platform-deployment.md`](llds/modok-platform-deployment.md) (design) and [`docs/adr/0014`](adr/0014-bifrost-native-gateway-supersedes-litellm.md) (decisions, superseding `docs/adr/0012`/`0013`). This runbook has three separate procedures — **do not conflate them**:

1. **Laptop dev-verification** — proves the installer and gateway logic work at all, on a dev machine that may already have oMLX/Quine present from earlier M4/manual setup (and may still have LiteLLM/PostgreSQL/Docker left over from M4D, pending separate operator-authorized removal per M4D-R.9).
2. **Primary Mac mini deployment acceptance** (M4 Pro, 24 GB) — the main MODOK/controller/Quine/oMLX host.
3. **Secondary inference machine** (48 GB) — runs oMLX only; registered as an additional Bifrost provider from the primary machine's (or its own) `~/.modok/config.toml`, never hardcoded by hostname/IP anywhere in this installer.

All commands below are `ops/modok-platform/modok-platform <verb>`, run from the repo root.

**Prerequisite:** a modern bash (>=4). macOS ships `/bin/bash` 3.2 (frozen there since 2006) and `#!/usr/bin/env bash` can resolve to it if Homebrew's bin isn't first on PATH — the installer detects this and re-execs under a capable bash if it can find one, but only if one exists on the machine at all. `brew install bash` once per machine before first use.

**Prerequisite, found real during M4D-R laptop acceptance — check on every machine before a real inference verification, including each Mac mini:** oMLX manages multiple local models with LRU-based eviction, but a model can be configured `"is_pinned": true` in `~/.omlx/model_settings.json`, which makes it permanently resident and defeats that eviction entirely. On a 24 GB machine, one ~26-27B-class 4-bit model already peaks at 21-23 GB (M4.6's own measurement); a second such model can never fit alongside a pinned one, and real inference calls fail with a generic `500`/`502` regardless of which model — the failure looks model-specific (it was first diagnosed as "Qwen-specific" in PR #53/M4D) but isn't; it's whichever model is requested *second*. Check pinning state before assuming a model-specific fault:

```bash
python3 -c "import json; d=json.load(open('$HOME/.omlx/model_settings.json')); [print(k, '->', v.get('is_pinned')) for k,v in d['models'].items()]"
```

Unpin anything that doesn't need to stay resident (edit the `is_pinned` value, back up the file first) before concluding a real model-routing failure is an oMLX defect rather than this configuration. See tracking issue #54 and `docs/development-workflow.md`'s M4D-R outcomes for the full real finding.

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

Per this milestone's own instruction, the three categories below are kept distinct rather than collapsed into one pass/fail — a unit-tested claim and a live-verified one are different strengths of evidence, and deployment acceptance on hardware that hasn't actually been touched is never claimed.

**Live-verified on this dev laptop (real install, real oMLX models, real services — not a fixture):**

- [x] Installer is repeatable: a second real `install` run reported the binary already healthy and took no action.
- [x] Local inference succeeds through the Bifrost backend — real Gemma ("The capital of France is Paris.") and real Qwen ("The capital of Japan is Tokyo.") both confirmed, after finding and fixing a real oMLX model-pinning fault (see the prerequisite note above).
- [x] Accounting is persisted (SQLite) and carries real correlation identifiers — confirmed directly against the real `logs.db` row from the real calls above.
- [x] Message content is confirmed absent from the accounting store itself (`verify_no_content_logging.sh`, run against the real database, not just the config/flag intent).
- [x] A real (not simulated) gateway/accounting failure could not result in an unauthorized cloud call — an under-provisioned virtual key during implementation produced a real `LLMBudgetUnavailableError`, not a mocked one.
- [x] Pre-existing Quine/oMLX deployments are provably untouched — both were in the same `stopped`/configured state after the real install as before it.
- [x] No Docker Desktop or PostgreSQL process required for the gateway path — confirmed via real `health` output throughout.
- [x] Configurable inference endpoints confirmed (config-driven registration, no hardcoded host/IP in the installer) — but only against endpoints on *this* machine; a genuinely remote second host is the Mac-mini acceptance item below, not claimed here.
- [x] Backup and restore confirmed — real `backup` on this laptop's actual `~/.modok/bifrost`, real `restore` from that backup, `config.db`/`logs.db` byte-identical before and after, `health` output unchanged.
- [x] Measured gateway memory — see § Memory measurement below.
- [x] Existing M4/M4D test suite remains green (root + controller `pytest`) and CI is green on the branch.
- [x] `PRODUCTION_EXECUTION_ENABLED` is still `False`; issue #45 is still open; no M5 work has begun.

**Unit-tested (hermetic fixtures), not live-exercised against this real install — deliberately not exercised for real, since doing so would require either deliberately breaking the install or fabricating a cloud-call attempt that has no configured route to take:**

- [ ] No automatic model substitution — `complete()` never sends a `fallbacks` body field, for any backend (`LLM-BIFROST-010`, unit-tested); corroborated by observation, not a dedicated adversarial test: every real call made during acceptance either returned the requested model's real answer or a real error, never a silent substitute.
- [ ] Rollback undoes only the steps a failed run's step log recorded as completed (`DEPLOY-PLATFORM-016`, unit-tested in `tests/test_modok_platform_deployment.py`) — not exercised against this laptop's real, currently-good install, since that would mean deliberately uninstalling it.
- [ ] No unauthorized cloud calls — true by construction (no cloud-capable backend is configured on this laptop at all, so there is nothing to attempt); `cloud_admission_ceiling`'s enforcement is unit-tested (`LLM-BIFROST-006`), not exercised against a real cloud route.

**Outstanding — Mac-mini deployment acceptance (tracked separately; do not infer from the laptop results above):**

- [ ] Primary Mac mini (M4 Pro, 24 GB): real install, real inference, real memory measurement.
- [ ] Secondary inference machine (48 GB): real oMLX, registered as a real second Bifrost provider from a genuinely remote host (not localhost) — the first real test of "configurable remote inference endpoints" against an actual second machine.
- [ ] LiteLLM/Docker/PostgreSQL removed from supported deployment dependencies (M4D-R.9) — only after the above is confirmed, and only with separate, explicit operator authorization to remove anything already installed on a real machine.

### Memory measurement (laptop, real)

| Component | Measurement | Notes |
|---|---|---|
| Bifrost, idle | ≈45 MB RSS | `ps -o rss` — trustworthy for a non-GPU-resident process. |
| Bifrost, one in-flight request | ≈131 MB RSS | Observed during a real request; settles back down afterward. |
| LiteLLM's equivalent (for comparison, ADR-0013) | 7.75 GB | This is Docker Desktop's own Linux VM **resource allocation** — the fixed tax of running the container runtime *at all*, measured before LiteLLM's own process did any work. ADR-0013 explicitly left LiteLLM's own process footprint **unmeasured in isolation** ("not yet measured... expected to be a modest footprint, low hundreds of MB"). The valid comparison is therefore infrastructure-overhead to infrastructure-overhead (45 MB vs. 7.75 GB), not "Bifrost's process vs. LiteLLM's process" — native Bifrost has no VM tax at all, which is the ~170x figure here; LiteLLM's own low-hundreds-of-MB guess, had it ever been measured, would have been roughly comparable to Bifrost's own process footprint. |
| oMLX, one model resident | ~15 GB RSS (measured this session) | Unaffected by the gateway replacement — this is oMLX's own model-weight memory, present regardless of which gateway sits in front of it. Consistent with M4.6's prior measurement (21-23 GB peak for one such model). |

---

## 5. Rollback / recovery

- A failed `install`/`upgrade` auto-rolls-back only the steps that run recorded as completed (`./ops/modok-platform/modok-platform rollback`), never a blind restore.
- A deliberate restore to a prior backup: `./ops/modok-platform/modok-platform restore --from <backup-id>` (list backups under `~/.modok/backups/`).
