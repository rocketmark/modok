# M.O.D.O.K.

<img align="right" width="320" src="docs/assets/MODOK-Project-Image.png" alt="MODOK"/>

**Mechanized Oracle Designed Only for Knowledge**

**A local-first, evidence-driven engineering agent controller with persistent diagnostic memory.**

MODOK connects the knowledge needed to understand a software system with the tools and AI models needed to work on it. It remembers how a system is built, how it fails, and how previous problems were resolved. It uses that knowledge to investigate new issues, construct focused context for workers, and execute narrowly scoped engineering tasks under explicit human authorization.

The goal is to make AI-assisted engineering less dependent on rebuilding context in every conversation, sending entire repositories to large models, or trusting an agent to decide for itself what it is allowed to do.

<br clear="right"/>

## Why MODOK?

Most engineering tasks begin with the same expensive discovery process:

- What part of the system is involved?
- What requirements, code, and tests govern its behavior?
- Has this problem happened before?
- What changed, and what evidence points to the cause?
- What is the smallest useful change, and how can we verify it?

People and AI agents repeatedly reconstruct this knowledge from scattered artifacts. MODOK makes those relationships durable and retrievable, then uses them to guide controlled engineering work.

It started as a diagnostic memory system for support and incident investigation. MODOK v2 builds on that foundation to become a controller for AI-assisted software engineering.

## How it works

```mermaid
flowchart TD
    A["GitHub issues and repository artifacts"] --> B["Diagnostic plane"]
    B <--> C[("Quine: relationship graph")]
    B --> D["Debug packets and candidate events"]
    D --> E["Human authorization"]
    E --> F["Execution controller"]
    F <--> G[("SQLite: durable run state")]
    F --> H["Context compiler"]
    H --> I["Deterministic tools"]
    H --> J["Local model workers"]
    H -. "Planned, opt-in" .-> K["Cloud model workers"]
    I --> L["Isolated Git worktree"]
    J --> L
    K -.-> L
    L --> M["Verification and policy gates"]
    M --> N["Evidence, issue updates, reviewable changes"]
    N --> O["Human review and merge"]
```

### 1. Remember and investigate

MODOK maintains a sparse, typed knowledge graph using [Quine](https://quine.io/). It connects features, modules, source files, specifications, tests, tickets, incidents, dependency changes, known issues, and prior fixes.

Rather than treating documents as interchangeable text chunks, MODOK follows explicit relationships back to the underlying evidence:

```text
Feature → specification → implementation → test
Issue → symptom → affected component → known problem → prior fix
```

Standing queries allow the diagnostic plane to detect when newly arriving evidence completes a known pattern, trigger an investigation, and enrich a GitHub issue without waiting for a manual search.

### 2. Compile the context

The context compiler resolves relevant references against a pinned Git revision and assembles a bounded, structured work packet. This can include:

- The objective and acceptance criteria.
- Relevant specifications and source excerpts.
- Affected paths and existing tests.
- Evidence from the diagnostic graph and prior investigations.
- Allowed operations, verification commands, and the expected result format.

MODOK can retrieve additional authorized evidence when a worker asks for it. Requests are limited by context size, retrieval count, and elapsed time. Reading a newly retrieved file does not grant permission to modify it.

### 3. Execute and verify

A deterministic controller governs the run lifecycle, repository access, permissions, task routing, retries, and verification. Models propose changes; the controller validates those proposals, applies permitted patches in an isolated Git worktree, and runs approved checks.

The intended production workflow is an authorized GitHub issue becoming a verified draft pull request for human review. If the work cannot be completed safely or verified, MODOK records a blocker rather than representing it as a success.

### 4. Use the right amount of intelligence

MODOK favors deterministic operations wherever possible and local models for well-scoped reasoning and implementation. Local inference runs through [oMLX](https://github.com/jundot/omlx), with native [Bifrost](https://github.com/maximhq/bifrost) available as an explicitly configured gateway for budget enforcement, request correlation, and usage accounting.

The next phase adds task decomposition into small, dependency-ordered work packets and optional cloud workers for problems that exceed local capabilities. Escalation will be governed by policy, not decided unilaterally by a worker.

## A separation of responsibilities

| Component | Responsibility |
| --- | --- |
| Git and repository artifacts | Authoritative engineering knowledge: source, specifications, tests, properties, and proofs |
| GitHub | Original issues, investigation updates, and pull requests |
| Quine | Source-backed diagnostic relationships and event detection |
| SQLite controller ledger | Durable run state, authorization evidence, retries, and artifact references |
| Context compiler | Task-specific evidence selection and bounded work packets |
| Deterministic controller | Execution policy, capabilities, state transitions, and verification |
| oMLX | Local model inference |
| Bifrost | Optional managed inference gateway and separate SQLite-based usage accounting |

The diagnostic and execution planes are separate processes connected through a versioned CLI/JSON contract. The graph is not a task queue, and the controller ledger is not a transcript archive.

## Design principles

- **Evidence over inference.** Knowledge is traceable to its source; model-generated findings are proposals until validated.
- **Local-first, not local-only.** Prefer inexpensive, deterministic tools and local inference; cloud access must be expressly authorized.
- **Bounded context and bounded work.** Give workers the evidence and permissions they need, not unrestricted repository access.
- **Deterministic control, probabilistic workers.** An AI model does not control its own authority, retry budget, or escalation.
- **Durable state without durable transcripts.** Persist run state and evidence pointers; resolve source content when needed.
- **Verification before completion.** A plausible patch is not a verified result.
- **Human authority.** Detection is not authorization. No autonomous merges, deployments, or credential changes.

## Specification-driven engineering

MODOK builds on [LID](https://github.com/jszmajda/lid), connecting design documents, requirements, implementation, and tests through traceable references.

The project itself uses design documents, architecture decision records, EARS-style requirements, a property register, and tests to make behavior explicit and verifiable. The roadmap extends this approach to MAPS property discovery and LAPS proof construction, with mechanical verification of the resulting artifacts.

## Current status

MODOK v2 is in active development. Production execution remains disabled while the controlled workflow is validated.

| Capability | Status |
| --- | --- |
| Quine-backed diagnostic memory, investigations, and debug packets | Implemented |
| Durable controller, authorization, capability registry, and worktree isolation | Implemented and exercised in controlled tests |
| Bounded context compiler and local worker patch execution | Demonstrated on development hardware with real oMLX inference and tests |
| Iterative context retrieval and resumption from persisted state | Demonstrated with a real local model |
| Native Bifrost gateway, budget checks, correlation, and content-suppressed accounting | Live-verified on development hardware |
| Mac mini deployment acceptance and production pilot | Pending |
| Cloud worker adapters, dependency-aware task decomposition, and escalation | Planned |
| MAPS/LAPS worker integration and multi-project production hardening | Planned |

For exact acceptance criteria, test evidence, outstanding issues, and hardware-specific limitations, see the [evolution plan](MODOK-Evolution-Plan.md). A successful fixture or laptop test does not imply production readiness or validation on other hardware.

## Getting started

The platform is designed for self-hosted operation, with the current managed deployment targeting Apple Silicon and local inference. The setup and runbook document prerequisites, configuration, supported commands, and deployment verification.

- [Setup guide](docs/setup.md)
- [Platform deployment and operations runbook](docs/modok-platform-runbook.md)
- [Diagnostic standing-query demo](docs/standing-query-demo.md)

For the existing diagnostic workflow, follow the standing-query demo. For controller development and local model validation, follow the runbook and the applicable milestone's acceptance gate before enabling execution on a real repository.

## Project documentation

| Document | Purpose |
| --- | --- |
| [Diagnostic high-level design](docs/high-level-design.md) | Knowledge graph, ingestion, retrieval, and investigations |
| [Controller high-level design](docs/controller-high-level-design.md) | Execution architecture, policy, and isolation |
| [Architecture decision records](docs/adr/) | Rationale and tradeoffs behind major design choices |
| [Controller property register](docs/controller-property-register.md) | Critical invariants and their evidence |
| [Evolution plan](MODOK-Evolution-Plan.md) | Roadmap, acceptance gates, and implementation status |
| [Development workflow](docs/development-workflow.md) | How to make, verify, and review changes |

## Inspiration

In a previous role, my team built a tool that helped on-call engineers orient themselves during high-severity incidents. It brought together recent changes, related tickets, affected customers, and other operational signals that otherwise lived in separate systems.

MODOK is an evolution of that idea: a software system should help engineers and agents understand where to look, what to do next, and what evidence supports their conclusions.

It is part of my broader **AI exocortex** project: building a persistent, structured knowledge and execution layer that augments human engineering judgment rather than replacing it.

MODOK is inspired by and builds on Jess Szmajda's [LID project](https://github.com/jszmajda/lid).
