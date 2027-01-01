# Development Workflow

A durable, repository-level workflow for agent-driven development, independent of any one session. It governs *process* (issues, branches, PRs, progress visibility, autonomy limits). It does not replace or restate the Linked-Intent Development (LID) methodology — see `CLAUDE.md` for that; this doc assumes LID runs underneath every milestone described here.

## Starting a milestone

1. **Read before acting.** Read `MODOK-Evolution-Plan.md` for the milestone's goal/items/gate, and check GitHub issues for an existing tracking issue before assuming one needs to be created.
2. **One tracking issue per milestone.** If none exists, create it before implementation begins (title matching the Evolution Plan's milestone name; body states the goal, subtasks, and gate — see #43/#46/#48/#50 for the established style). Never create a second tracking issue for a milestone that already has one.
3. **Branch + draft PR, early.** Create the feature branch and open a **draft** PR linking the tracking issue as soon as it's practical to describe what the milestone will do — not after the work is finished. Never open a second PR for a milestone that already has one open.

## During the milestone

4. **Keep the tracking issue's checklist current.** As each subtask (e.g. M4D.3) completes, check it off on the issue — don't let the issue go stale while work continues elsewhere.
5. **Post progress as it happens, not in a retrospective batch.** Meaningful findings (including negative ones — a dependency incompatibility, a design dead-end), decisions, blockers, and verification results go on the issue or PR when they occur. A session that reconstructs state from git history alone should still be able to tell a true story of what happened and why from the issue/PR comments.
6. **Follow LID, and MAPS/LAPS where the change touches a safety-critical property or a proof obligation.** This doc doesn't change that requirement; it's additive process around it.
7. **Work autonomously through the full milestone.** Don't stop for approval at ordinary implementation decisions. Stop and ask when: a decision reverses an already-accepted architectural choice, a real installation/side effect would hit a developer's or the Mac mini's actual machine (a persistent service, a new heavyweight dependency like a container runtime), or something is genuinely ambiguous enough that proceeding risks wasted work.
8. **Preserve existing functionality.** Run the full relevant regression suite(s) before considering any change done — not just the new tests for this milestone.
9. **Check CI, not just local runs.** Before declaring a milestone complete, confirm the relevant CI workflows pass on the branch, not only that tests pass locally.

## Dependency preflight (mandatory, before selecting an external dependency)

Before a new external dependency (a package, a container image, a service) is written into an ADR, an LLD, or code — not after something built on it fails — mechanically verify, with a deterministic command, not by reading documentation or a search summary:

- **It exists at the exact version/tag intended.** Documentation and release pages describe intent; the registry/index is the only source of truth for what's actually published, and the two disagree often enough that this step has already caught real cases (see Outcomes below).
- **Its supported installation method**, when more than one exists (native package vs. official container image, for instance) — prefer whichever one the vendor's own docs recommend for the feature set actually needed, not whichever is easiest to script.
- **Platform compatibility** — for a container image specifically, that it actually publishes a manifest for the target architecture (e.g. `linux/arm64` for Apple Silicon), not just that *an* image with that tag exists.
- **Known security issues** against the exact version/tag, not a generic "latest."

Two reusable, deterministic scripts do this without an LLM research pass each time:

- `scripts/dependency-preflight/check-container-image.sh <image:tag> [platform]` — resolves the tag's real manifest, confirms the target platform is published, prints its digest (pin this, not just the tag, before deploying it — see the script's own note on index vs. per-platform digests).
- `scripts/dependency-preflight/check-pypi-package.sh <package> <version>` — confirms the version exists on PyPI and queries OSV.dev for known advisories affecting it. Not a complete substitute for a targeted advisory search (OSV's PyPI/GHSA coverage can lag or miss an advisory with no CVE number — this happened once already, see Outcomes below) — run both, not either.

Record each check's real output (not a paraphrase) in the tracking issue when the dependency is first chosen.

## Handling an unexpected technical failure

- Build a minimal, reproducible case before theorizing.
- Check official docs, supported versions, and known upstream issues before trying speculative fixes — and verify what the docs claim against reality with the preflight scripts above, since a documentation page or a search-summarized page has already been wrong more than once on this project (an image tag matching a PyPI version number that didn't exist on the registry; a tag-resolution host that wasn't the actual auth realm).
- Form one explicit hypothesis at a time and test it.
- **Timebox exploratory debugging**: 20 minutes or three evidence-based attempts, whichever comes first. There is no automatic extension for "one more attempt" — when the timebox is hit, stop.
- At the timebox: (1) stop executing further experiments, (2) record the evidence gathered so far on the tracking issue, (3) present the blocker, the real alternatives, their trade-offs, and a recommendation, (4) await a decision, or continue independent work the blocker doesn't affect, while waiting.
- Prefer the least invasive fix that's actually supported.
- Never introduce a major new infrastructure dependency, or reverse an already-accepted architectural decision, without the operator's explicit approval.

### Outcomes this process has already produced (M4D)

- Caught `litellm==1.112.7` (the originally-planned pin) inside a critical security advisory's affected range before it was ever installed.
- Caught that `ghcr.io/berriai/litellm:v1.112.9` — a tag a rendered GitHub release page and a web-search summary both asserted exists — returns HTTP 404 on the actual registry; the real image lives at a different host (`docker.litellm.ai`) with a version-matching tag, found only by querying the registry directly.
- Caught that the preflight script's own first version assumed every registry serves its own OAuth token endpoint (true for `ghcr.io`, not universal) — found by actually running it against `docker.litellm.ai`, which returned 401 until the script was fixed to parse the real `WWW-Authenticate` challenge instead of assuming.

### Outcomes this process has already produced (M4D-R)

- **Found the real root cause of a fault M4D's own PR #53 had already investigated and scoped out as "pre-existing, Qwen-specific."** Live verification on this dev laptop reproduced the same generic failure M4D saw, but this time against *both* local models (Gemma and Qwen), not just Qwen — the different symptom was the clue that "Qwen-specific" was never the real boundary. Root-caused to `~/.omlx/model_settings.json` having `gemma-4-26B-A4B-it-MLX-4bit` set `is_pinned: true`, permanently resident and defeating oMLX's own documented LRU-based memory management entirely — so a second large model could never fit alongside it on this 24 GB machine, regardless of which model was requested second. Unpinning it (a settings value, not a code change) fixed both routes. Recorded in `docs/modok-platform-runbook.md` and on tracking issue #54 so a future session doesn't re-discover this from scratch, or re-accept "pre-existing, out of scope" as the final word on a fault that was actually fixable.
- Found, live, that Bifrost's own documented fields for granting a virtual key access to a provider's keys (`allow_all_keys` + `keys`) silently denied every key despite `allow_all_keys: true` — the real field is `key_ids` (`["*"]` for every key). Found only by querying Bifrost's own API docs for the *specific* endpoint after two failed live attempts at the more intuitively-named fields, not assumed from the general governance overview.
- Found, live, that a Bifrost provider's `network_config.base_url` must be the bare host root — a `/v1`-suffixed value (the convention this project's own oMLX `endpoint` config already uses) produces a broken double `/v1/v1/...` upstream request, because Bifrost's OpenAI-compatible client appends the version path itself.

## Finishing a milestone

10. **Mark the PR ready for review at the milestone's acceptance gate** (not before — a gate is a real checkpoint, not a formality). **Never merge without the operator's explicit authorization**, regardless of how green everything looks.
11. **Resuming cold, in a new session:** reconstruct current state from the Evolution Plan, the tracking issue, the PR, and git history — in that order — before doing anything else. Don't assume a milestone needs starting from scratch just because the current session has no memory of it.
12. **Never duplicate.** Before creating an issue or PR, check whether one already exists for this milestone/branch and continue it instead.

## PR template

`.github/pull_request_template.md` captures acceptance criteria, spec traceability (which EARS IDs this closes), testing evidence, and outstanding limitations — fill it in rather than writing free-form.
