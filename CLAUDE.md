# CLAUDE.md — modok

## LID Mode: Full

Two arrows coexist in this repository as of the M0 architectural review (2026-12-30):

- **Diagnostic Memory plane** — HLD `docs/high-level-design.md`, code in `src/modok/`. Existing EARS prefixes (`SI-`, `DEMO-`, `CLI-`, `FESC-`, `RCESC-`, `RP-NORM-`, …) are unchanged.
- **Execution Controller plane** — HLD `docs/controller-high-level-design.md`, code in `controller/` (its own `pyproject.toml`, independent process). EARS prefix family `CTRL-*`. The CLI/JSON service boundary between the two planes (`docs/adr/0002`, `0008`, `0011`) uses the `CLI-JSON-*` family, owned by the diagnostic plane since `retrieve`/`recall`/`events`/`llm-complete` all live in `src/modok/cli/`.

Cross-cutting architectural decisions spanning both planes live in `docs/adr/` (not edited in place once accepted — see `docs/adr/README.md`). Critical invariants are tracked in `docs/controller-property-register.md`.

## Development Workflow (MANDATORY, applies across sessions)

**Consult `docs/development-workflow.md` for how milestones move through issues, branches, PRs, and progress visibility** — tracking-issue-first, draft-PR-early, progress posted as it happens, autonomous within a milestone but gated at architectural reversals and real-machine side effects, ready-for-review (never merged) at the acceptance gate. This is process scaffolding around LID below, not a replacement for it.

## Linked-Intent Development (MANDATORY)

**Consult the `linked-intent-dev` skill for ALL code changes, in either plane.** All changes flow through the arrow of intent in one direction:

```
HLD → LLDs → EARS → Tests → Code
```

- **New features and refactors**: full six-phase workflow (HLD check → LLD check/draft → EARS → intent-narrowing edge audit → tests-first → code).
- **Bug fixes**: walk the arrow like any other change — find where behavior diverged from intent and cascade from there. No short-circuit.
- **If unsure**: use the full workflow.
- **Cross-plane changes** (e.g. a change to the Event Journal or the CLI/JSON contract touches both planes): treat the two arrows' segment boundary the same as any other segment boundary — cascade freely within one plane's segment, pause and confirm before cascading into the other plane.

Stop after each phase for user review. Mutation, not accumulation — docs reflect current intent, not history. ADRs are the one exception: append-only, superseded by a new ADR rather than edited, per `docs/adr/README.md`.

### Navigation

| What you need | Where to look |
|---|---|
| Diagnostic plane HLD | `docs/high-level-design.md` |
| Controller plane HLD | `docs/controller-high-level-design.md` |
| Architectural decision records | `docs/adr/` |
| Critical invariants (MAPS) | `docs/controller-property-register.md` |
| Low-level designs | `docs/llds/` (shared directory; filename/prefix indicates owning plane) |
| EARS specs | `docs/specs/` (shared directory; prefix indicates owning plane — see prefix list above) |

### Terminology

- **HLD**: High-Level Design — one per plane: `docs/high-level-design.md` (diagnostic) and `docs/controller-high-level-design.md` (controller). A deliberate exception to "one HLD per project" — see `docs/adr/0001-controller-plane-separation.md`.
- **LLD**: Low-Level Design — detailed component design doc in `docs/llds/`. One per intent component.
- **EARS**: Easy Approach to Requirements Syntax — structured one-line requirements with globally unique IDs in `docs/specs/`. Markers: `[x]` implemented, `[ ]` active gap, `[D]` deferred. Note: these markers have been found to drift from actual implementation status (see M0 audit in `MODOK-Evolution-Plan.md`) — verify against code/tests for specs this important, don't trust the marker alone.
- **ADR**: Architectural Decision Record — cross-cutting, dated, append-only decision log in `docs/adr/`, for choices that don't have a single owning HLD/LLD. Distinct from the HLD's own "Key Design Decisions," which stays the right place for decisions local to one plane.
- **Arrow**: the unidirectional chain from vision to code (HLD → LLDs → EARS → Tests → Code). Strictly a DAG of intent. This repository has two arrows (above).
- **Arrow segment**: the territory owned by one LLD — the LLD itself plus the specs, tests, and code that cite its EARS IDs. Within-segment cascade is free; across-segment cascade pauses. A plane boundary is always a segment boundary.
- **Cascade**: propagating a change downstream through the arrow so adjacent levels stay coherent.

### Code annotations

Annotate code and tests with `@spec` comments citing EARS IDs:

```
// @spec AUTH-UI-001, AUTH-UI-002
```

Place the annotation at the *entry point of the behavior's implementation graph* — the topmost function or module owning the specified behavior, not every helper. When a behavior spans multiple subsystems (UI + API + database, for example), annotate at the entry point in each subsystem. Tests follow the same rule: annotate the test that directly exercises the spec, not every inner assertion.
