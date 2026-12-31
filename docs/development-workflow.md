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

## Handling an unexpected technical failure

(See also the dependency-failure checklist this was adapted from, recorded for M4D in its own tracking issue.)

- Build a minimal, reproducible case before theorizing.
- Check official docs, supported versions, and known upstream issues before trying speculative fixes.
- Form one explicit hypothesis at a time and test it.
- **Timebox exploratory debugging**: roughly 20 minutes or three evidence-based attempts, whichever comes first, before stepping back to reassess rather than continuing to iterate.
- Record what was tried and found — including failed attempts — on the tracking issue.
- Prefer the least invasive fix that's actually supported.
- Never introduce a major new infrastructure dependency, or reverse an already-accepted architectural decision, without the operator's explicit approval. Present the evidence, the real alternatives, their trade-offs, and a recommendation — let them decide.

## Finishing a milestone

10. **Mark the PR ready for review at the milestone's acceptance gate** (not before — a gate is a real checkpoint, not a formality). **Never merge without the operator's explicit authorization**, regardless of how green everything looks.
11. **Resuming cold, in a new session:** reconstruct current state from the Evolution Plan, the tracking issue, the PR, and git history — in that order — before doing anything else. Don't assume a milestone needs starting from scratch just because the current session has no memory of it.
12. **Never duplicate.** Before creating an issue or PR, check whether one already exists for this milestone/branch and continue it instead.

## PR template

`.github/pull_request_template.md` captures acceptance criteria, spec traceability (which EARS IDs this closes), testing evidence, and outstanding limitations — fill it in rather than writing free-form.
