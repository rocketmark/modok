# ADR-0013: LiteLLM runs containerized; Postgres/Quine/oMLX/MODOK/controller stay native (amends ADR-0012)

Status: Superseded by [0014](0014-bifrost-native-gateway-supersedes-litellm.md) (2027-01-01) — the packaging defect this ADR worked around with a container is specific to LiteLLM; Bifrost (a native Go binary) has no equivalent defect, so the native-host-services stance ADR-0012 originally took is restored, not abandoned. Kept in full below, unedited, as the historical record this project's ADR convention requires.
Date: 2026-12-31

## Context

ADR-0012 settled on native host services for the entire platform, including LiteLLM, citing Quine's own "not Docker" precedent and the shared 24 GB unified-memory budget (ADR-0006). Live verification on the dev laptop falsified the "LiteLLM can run native, pip/pipx-installed" half of that decision.

### Minimal reproduction

1. `pipx install "litellm[proxy,extra_proxy]==1.112.9"` (the `extra_proxy` extra was itself a real finding — without it, the Prisma CLI toolchain needed for Postgres migrations is absent entirely; `pip install 'litellm[proxy]'` alone is not enough).
2. Provision a Postgres role/database, render `config.yaml` with a `database_url`, run `prisma generate` against `litellm/proxy/schema.prisma`.
3. Start `litellm --config config.yaml --port 4000`. Fails: `proxy_server.py`'s `setup_prisma_client` → `prisma_engine.py`'s `initialize_query_engine` → `from prisma.builder import dumps` → `ModuleNotFoundError`-equivalent import failure, because pip resolved `prisma==0.15.0` under litellm's own loose `prisma>=0.11.0,<1.0` constraint, and `prisma` renamed that module to `prisma._builder` in its `0.14.0` release (August 2024) — over two years before this attempt, with no newer `prisma` release since.
4. **Attempt 1** (hypothesis: pin to the last `prisma` release before the rename): `pipx inject litellm "prisma==0.13.1" --force`, regenerate the Prisma client. Different failure: `litellm_proxy_extras` (version `0.4.121.post3`, litellm's own bundled migration-toolchain package) raises `ImportError: cannot import name 'CREATE_MANY_SKIP_DUPLICATES_UNSUPPORTED' from 'prisma._constants'` — the opposite direction: this vendored code expects a *newer* `prisma` internal symbol than `0.13.1` provides.
5. **Attempt 2** (hypothesis: attempt 1's failure was stale-generated-file contamination from the earlier `0.15.0` generate, not a real incompatibility): full clean reinstall (`pipx uninstall litellm`, reinstall, inject `prisma==0.13.1` *before* ever running `prisma generate` for the first time in that venv), then generate fresh. Identical `CREATE_MANY_SKIP_DUPLICATES_UNSUPPORTED` `ImportError`. This rules out stale artifacts: `litellm==1.112.9` itself (via `proxy_server.py`) expects the pre-`0.14.0` `prisma.builder` path, while `litellm_proxy_extras==0.4.121.post3` (bundled with that *same* litellm release) expects a post-`0.13.1` `prisma._constants` symbol. No single version in litellm's own declared `prisma>=0.11.0,<1.0` range satisfies both of litellm's own internal consumers at once, based on the two data points above — litellm's own version constraint is looser than its own code actually tolerates.

Two evidence-based attempts, each testing one explicit hypothesis, consistent with `docs/development-workflow.md`'s debugging checklist — stopped and escalated to the operator rather than continuing to guess at `prisma` versions in the gap between `0.13.1` and `0.15.0` (`0.14.0` itself untested; a third attempt was available but not spent speculatively once the "which internal consumer wants what" picture was already clear from two data points).

### Why the official Docker image avoids this

LiteLLM's own documented, vendor-recommended path for the self-hosted DB-backed proxy (budgets, virtual keys, spend tracking — exactly what M4D needs) is its official Docker image. The image bundles a `prisma`/`litellm`/`litellm_proxy_extras` triple that BerriAI's own CI builds and tests together at a fixed point in time, not a triple `pip`'s resolver assembles fresh against a loose version range at each installer's own install time. This is architecturally the same kind of gap M4's own benchmark work found between "what a spec sheet promises" and "what's actually true when run" — here, "what the package's own declared constraints permit" versus "what its own code actually requires."

## Decision

**LiteLLM runs as a container, from its official image, pinned by digest to the exact build matching `litellm==1.112.9`.** PostgreSQL, Quine, oMLX, MODOK, and the controller are unaffected by this finding and remain native, exactly as ADR-0012 decided — this is a one-component amendment, not a reversal of the broader native-first stance.

### Image reference preflight (mechanical, not assumed — `scripts/dependency-preflight/check-container-image.sh`)

Finding the correct reference took three real wrong turns, each caught by querying the registry directly rather than trusting a rendered page:

1. `ghcr.io/berriai/litellm-database:v1.112.9` and `ghcr.io/berriai/litellm:v1.112.9` — both the plausible-looking defaults, and both return HTTP 404 on the actual registry. LiteLLM's container image tag counter is decoupled from its PyPI version counter; `v1.112.9` is not a published image tag at all on `ghcr.io`.
2. The project's own `docker-compose.yml` (fetched from source, not a rendered page) pins to `docker.litellm.ai/berriai/litellm:main-stable` — a rolling alias, resolved here to confirm it works at all (digest `sha256:3da50b8ad7c69c7188b1da1bde3c42f0b60d87abdf4d931a374e916dfc041c31`, baking in `litellm==1.116.0` at the time of this check) but rejected as the actual pin: a tag whose content changes over time is not a reproducible pin, regardless of how it's recorded.
3. `docker.litellm.ai/berriai/litellm:1.112.9` (no `v` prefix, a different registry host than `ghcr.io`) — **this is the real, version-matching tag**, found only after directly querying `docker.litellm.ai`'s registry API rather than continuing to guess variants of the `ghcr.io` naming. `docker.litellm.ai` turned out to be a vanity domain in front of `ghcr.io` (confirmed via its `WWW-Authenticate` challenge, which names `ghcr.io/token` as the real auth realm), not a separate image store.

**Verified, pinned reference:**
- Image: `docker.litellm.ai/berriai/litellm:1.112.9`
- Confirmed baked-in version (`docker run --rm <image> --version`): `LiteLLM: Current Version = 1.112.9` — exact match, not inferred from the tag name.
- Confirmed `linux/arm64` manifest present (required for the Mac mini and this dev laptop, both Apple Silicon): yes, alongside `linux/amd64`.
- **Pinned digest (the multi-arch index, not a single platform's manifest — this is what `docker pull <image>@<digest>` should reference so the pull stays portable):** `sha256:ce8b88299038cd2edeead957e7dd93612b3598e6b33b41be98d85f91998f0ff9`.
- OSV.dev advisory check (`scripts/dependency-preflight/check-pypi-package.sh litellm 1.112.9`): no advisories matched at check time — this does not contradict ADR-0012's own earlier finding (the `1.112.7` advisory with no CVE number) since OSV's GHSA coverage is not guaranteed complete; both checks are run, neither alone is trusted as sufficient.

Consequences for the installer (`ops/modok-platform/`):
- LiteLLM's discovery/install/start/stop move from `pipx`/launchd to `docker ps`/`docker run`/`docker stop` against a named container.
- The master-key/scoped-key credential design (ADR-0012) is unchanged — it's orthogonal to how LiteLLM's process is hosted.
- `config.yaml` is mounted into the container rather than referenced by a local path launchd would read directly.
- Docker Desktop becomes a new, seventh platform component the installer must discover (present/absent, running/stopped) before it can do anything with LiteLLM.

### Operational and memory implications of adding a container runtime (measured on this laptop, not merely assumed)

- Docker Desktop for Mac runs containers inside a Linux VM (LinuxKit), not natively — this is Docker's own documented architecture, unlike Quine's JVM or oMLX's Metal process, neither of which needs a VM.
- **Real measurement, this laptop, Docker Desktop 4.103.0, fresh install:** `docker info` reports the VM provisioned at **7.748 GiB RAM / 10 CPUs by default** — not the ~2 GB this ADR originally estimated from generic published defaults before Docker was actually installed. That estimate was wrong; this is the corrected, measured figure, consistent with this project's own "no cap until measured" discipline (ADR-0006) — including catching its own prior guess as wrong, not just validating it.
- **7.75 GB is ~32% of the entire 24 GB shared unified-memory budget**, reserved for Docker's VM alone, before LiteLLM's own container does any work — a materially larger tax than first assumed, and one that directly competes with oMLX, which M4.6 measured using 21–23 GB of this same 24 GB on this same class of machine. **The default allocation is not acceptable as-is for the Mac mini** and must be reduced (Docker Desktop → Settings → Resources) before LiteLLM is brought up there; this is a required runbook step (`docs/modok-platform-runbook.md`), not optional tuning. No scriptable CLI/config path to set this was found in this Docker Desktop version (`docker desktop settings` exposes no resource subcommand; the legacy `~/Library/Group Containers/group.com.docker/settings.json` file this feature used in older releases doesn't exist in 4.103.0) — reducing it is a manual, one-time GUI step per machine.
- LiteLLM's own proxy process, inside its container, is a router/accounting service with no model weights resident — expected to be a modest footprint (low hundreds of MB) on top of the VM's own baseline; not yet measured in isolation as of this ADR (the VM-level number above is what's confirmed real).
- Operationally: one new daemon to discover/start/stop and manually tune on each machine; one new credential/config surface (container env vars + a mounted file, rather than a local path a launchd job reads directly); the increase in installer complexity is real but bounded to exactly this one component.

## Alternatives considered

- **Keep debugging the pip/pipx path further** (e.g. try `prisma==0.14.0`, the one untested point in the gap). Rejected for now — two evidence-based, hypothesis-driven attempts already isolated the actual conflict (two of litellm's own internal consumers disagreeing with each other, not merely "the wrong single pin"); a third speculative version guess without a new hypothesis would violate the project's own debugging discipline. Revisit if the Mac-mini deployment surfaces a reason to.
- **Drop PostgreSQL-backed LiteLLM accounting entirely**, keeping LiteLLM as a stateless router only. Rejected — the task's explicit architectural requirement is PostgreSQL-backed persistent accounting; dropping it isn't a smaller version of M4D, it's a different, unapproved milestone.
- **Containerize everything** (Quine, oMLX too). Rejected — Quine already has an explicit "not Docker" precedent with its own stated rationale (`docs/high-level-design.md`); oMLX needs direct Metal/GPU access Docker Desktop's Linux VM cannot provide at all. Neither has the packaging problem LiteLLM does.

## Consequences

Docker Desktop is a new dependency on any machine running LiteLLM through this installer, with the resource cost quantified above (estimated, to be measured for real once installed). The installer's LiteLLM-specific scripts need reworking around container lifecycle commands; this is tracked as the remaining work on issue #52 before M4D's acceptance gate can be reached. Installing Docker itself — on this laptop, specifically — is a separate decision from this ADR's architectural one, and requires its own explicit approval before being executed.
