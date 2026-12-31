# Ingestion Pipeline

## Context and Design Philosophy

The ingestion pipeline is MODOK's write path for trusted knowledge. It reads design docs, testing docs, code maps, known issues, resolved tickets, and runbooks, then writes typed, validated nodes and edges into Quine.

The core discipline: **the parser is mechanical; the LLM is a proposer.** No LLM output is written to Quine without passing through a validation gate. The graph is only as trustworthy as the ingestion pipeline that feeds it.

Three principles govern every decision in this layer:

- **Convention + registries are truth for structure.** Doc type and feature ownership are inferred from path conventions and the arrow index. Registries supply module, source file, and test file lists. Frontmatter is an override escape hatch, not a requirement.
- **Fail loudly on invalid references.** A doc that resolves to a feature slug not in the feature registry is an error. The graph must not contain dangling references.
- **Idempotent by design.** Running ingestion twice on the same inputs produces the same graph. Re-ingesting after a doc or commit edit updates stale properties; it does not create duplicates.

## Ingestion Trigger Model

Ingestion runs are triggered by a git post-commit hook, installed per-project via `modok init`. The hook runs after any commit that touches paths registered in `~/.modok/config.toml` for the project (docs, registries, tickets).

The hook is opt-in — `modok init --project stagehand --repo ./` installs it. It does not run on every commit unconditionally; it checks whether any changed file matches the project's registered ingestion paths before invoking the pipeline. On a commit that touches only source code, the hook exits immediately.

`modok init` appends a clearly marked MODOK section to any existing post-commit hook rather than overwriting it. If a MODOK section already exists in the hook, it replaces only that section. It never errors out because another hook tool is present.

Manual invocation is always available:

```bash
modok ingest --project stagehand                    # docs and registries
modok ingest --project stagehand tickets/T-001.md    # a single customer ticket file
modok extract-code-map --project stagehand           # code map (source tree facts)
```

A CI step can be added later to keep the shared Mac mini's graph in sync with the remote repo.

## Commit SHA Tracking

The following node types carry commit SHA fields:

| Node | Field | Required? | Purpose |
|---|---|---|---|
| `Fix` | `commit_sha` | Required | The commit that introduced the fix |
| `ResolutionEvent` | `commit_sha` | Required | The commit at time of resolution |
| `KnownIssue` | `commit_sha` | Optional | The commit that introduced the issue, if known |

The ingestion pipeline populates `commit_sha` from `git log --format=%H -1 -- <file_path>` on the file being ingested, using the most recent commit that touched that file. For `Fix` and `ResolutionEvent`, the SHA is required in the source YAML; ingestion fails loudly if it is missing.

When ingestion is run manually with uncommitted changes in the working tree, the pipeline emits a visible warning: "working tree is dirty — SHA on ingested nodes reflects last commit, not current state." Ingestion completes normally; the SHA is diagnostic metadata, not a key.

## Source Formats

### Supported file types (v1)

```
.md   .mdx   .yaml   .yml
```

### Doc discovery — three-tier approach

Doc metadata is inferred from conventions and registries. Frontmatter is an override only; no doc requires it.

**Tier 1 — Arrow-index-driven (primary)**

Walk `docs/arrows/index.yaml`. For each arrow entry, discover the associated docs by following the registered paths:

| Arrow field | doc_type assigned |
|---|---|
| `arrow_doc` | `hld` |
| `lld` | `lld` |
| `specs` | `spec` |

Feature is the arrow's `id`. Modules, source_files, and test_files are looked up from `features.yml` and `modules.yml` — the registries are the source of truth. No frontmatter required for any of these.

Any of `arrow_doc`, `lld`, or `specs` may be a YAML list instead of a single string, when a feature genuinely spans more than one doc of that type (e.g. a client-side and a Pi-side LLD for one arrow). Each path in the list is ingested as its own Tier-1 doc record with the same `doc_type` and `feature`.

**Tier 2 — Path-based inference (secondary)**

After Tier 1, scan `docs/` for any `.md` file not already discovered. Infer `doc_type` from the containing directory and `feature` from the filename stem:

| Directory | Inferred doc_type | Feature inference |
|---|---|---|
| `docs/llds/` | `lld` | stem (`pi-agent.md` → `pi-agent`) |
| `docs/arrows/` | `hld` | stem |
| `docs/specs/` | `spec` | stem, stripping `-specs` suffix if present |
| `docs/` (root) | `hld` | stem |
| Other `docs/**` | attempt inference | stem |

After inference, look up the inferred feature slug in `features.yml`. If found: ingest with full registry-derived metadata. If not found: proceed to Tier 3.

**Tier 3 — Unregistered**

Docs that do not resolve to a known feature slug after Tier 1 and Tier 2 are assigned `doc_type: unregistered`. They are ingested as bare `Doc` nodes with no `Feature`, `Module`, or `File` edges. They are surfaced in the ingestion report as a discovery signal:

```
3 unregistered docs (no matching feature slug):
  docs/frontmatter.md
  docs/new-extraction-brainstorm.md
  docs/archived/hifi-brainstorm.md
```

Unregistered docs are not errors or warnings. They indicate docs that need an arrow, a manual frontmatter override, or deletion.

**Frontmatter as override**

Any inferred field can be overridden by an explicit frontmatter block. The override need only declare the fields being overridden:

```yaml
---
modok:
  feature: pi-agent          # overrides stem inference
  doc_type: adr              # overrides directory inference
---
```

Fields not present in frontmatter fall through to inference. A doc with no frontmatter at all is fully inference-driven.

### Inline MODOK blocks

Within doc body, structured facts are declared in fenced MODOK blocks:

```markdown
## Failure Modes

### Version mismatch

```modok
kind: failure_mode
id: shtp-version-mismatch
symptom: Agent sends v2 header; client rejects with "unsupported version"
affects:
  - feature:shtp-receiver
  - module:shtp
relevant_files:
  - agent/src/shtp.c
relevant_tests:
  - agent/tests/test_shtp.c
```
```

### Known issue and fix blocks

```markdown
## Known Issues

### Version mismatch corrupts calibration

```modok
kind: known_issue
id: ki-shtp-version-mismatch
summary: Client rejects v2 header due to version field mismatch
status: open
affects:
  - feature:shtp-receiver
error_signatures:
  - shtp-version-mismatch
fixes:
  - fix-shtp-version-offset
```
```

`error_signatures` and `fixes` are optional lists on a `known_issue` block. Each entry writes an edge — `error_signatures` writes `KnownIssue -[:HAS_ERROR]-> ErrorSignature`; `fixes` writes `KnownIssue -[:RESOLVED_BY]-> Fix`. Both follow the confidence-1.00, no-existence-check convention already used for `affects`: a `known_issue` block is source-of-truth, MODOK-block-declared content, so the edge target may be written as a shell node if the referenced `Fix`/`ErrorSignature` hasn't been ingested yet in this run (`quine-client.md § Edge-before-node writes are permitted`) — the target is expected to be promoted to a full node by its own ingestion (a `fix` block or a doc's frontmatter `error_signatures`), not invented here.

These two edges are what let a standing query (`docs/llds/standing-queries.md`) observe that a `KnownIssue` already has a documented fix for a known error — before this addition, `KnownIssue -[:HAS_ERROR]->` and `KnownIssue -[:RESOLVED_BY]->` were schema-documented and DRE-consumed (`diagnostic-retrieval-engine.md`, `modok diagnose`) but not written by any ingestion code path; they were only exercised by hand-built test fixtures.

### Ticket YAML

```yaml
ticket_id: gh-142
source_system: github
feature: shtp-receiver
symptoms:
  - pose-dropout
observed_errors:
  - shtp-version-mismatch
environment:
  platform: windows
status: unresolved
```

### Resolution YAML

```yaml
ticket_id: gh-142
source_system: github
feature: shtp-receiver
error_signature: shtp-version-mismatch
root_cause: Client was comparing version field at wrong byte offset
fix:
  kind: code_fix
  fix_id: fix-shtp-version-offset
  commit_sha: a3f9c12
  files_changed:
    - client/shtp_receiver.py
tests_added:
  - client/tests/test_shtp_receiver.py
commit_sha: a3f9c12
status: resolved
```

## Registries

All registries live in the project repo under `registries/` at the repo root. They are version-controlled alongside the docs they describe, travel with the code, and are reviewed in PRs. The `~/.modok/config.toml` points to the project repo root; MODOK finds registries at `{repo_root}/registries/`.

`~/.modok/` is for runtime state only (graph data, config, PID file) — never for source-of-truth metadata.

### Feature registry (`features.yml`)

```yaml
features:
  shtp-receiver:
    name: SHTP Receiver
    product_area: networking
    aliases:
      - shtp receiver
      - shtp v2
```

### Module registry (`modules.yml`)

```yaml
modules:
  shtp:
    name: SHTP
    source_roots:
      - agent/src
    test_roots:
      - agent/tests
```

### Error signature registry (`errors.yml`)

```yaml
errors:
  shtp-version-mismatch:
    text: "unsupported version"
    feature: shtp-receiver
    module: shtp
    tags:
      - protocol
      - versioning
```

### Doc type registry (`doc-types.yml`)

```yaml
doc_types:
  hld:
    required_fields:
      - feature
      - product_area
  lld:
    required_fields:
      - feature
      - modules
      - source_files
  testing:
    required_fields:
      - feature
      - test_files
  known-issue:
    required_fields:
      - feature
      - error_signatures
```

## Git History Ingestion

### Command interface

```bash
modok ingest-git --project <slug> [--repo <path>] [--full] [--since <date>] [--max-commits N]
```

- `--full` — import all history; no lookback limit. Use for initial bootstrap only.
- `--since <date>` — import commits after this date (ISO-8601). Overrides `--max-commits`.
- `--max-commits N` — import at most N commits. Default: 500.
- Default (no flags): import commits from the last 6 months, up to 500 commits.

The post-commit hook calls `modok ingest-git` automatically after each commit, adding exactly one commit node per trigger.

### What is imported

Only commits that touch **registered source files** — files that appear in any feature's `source_files` list in `features.yml`, or in any doc path registered in the arrow index — are imported. Commits touching only unregistered files are skipped.

This filter is applied using `git log --diff-filter=ACMR -- <registered_files>` to avoid importing infrastructure commits (dependency lock updates, CI config changes) that are irrelevant to the feature graph.

### Commit node schema

```
Commit
  id:           idFrom("Commit", projectSlug, sha)
  sha:          str               # full 40-char SHA
  timestamp:    datetime          # ISO-8601, author date
  author_name:  str
  author_email: str
  message:      str               # first line only, max 120 chars
  branch:       str | null        # branch name at time of ingest; null if detached
```

### Edge: TOUCHES

For each file changed in an imported commit (added, modified, renamed, deleted):

```
(:Commit)-[:TOUCHES {change_type: "M" | "A" | "D" | "R"}]->(:File)
```

`change_type` mirrors git's diff filter codes. Deleted files (`D`) create the edge even if the `File` node has no current on-disk presence — the commit is historical record.

### Incremental ingestion

The pipeline tracks the most recently ingested SHA per project in `~/.modok/config.toml` under `[projects.{slug}] last_git_sha`. On incremental runs:

1. Read `last_git_sha` from config.
2. Run `git log {last_git_sha}..HEAD -- <registered_files>`.
3. Import only new commits.
4. Update `last_git_sha` to `HEAD` SHA after a successful run.

On the first run (no `last_git_sha`), the lookback window applies.

### Enabling temporal queries

Commit nodes enable queries such as:

- "Which commits have touched both `tracker.c` and the pi-agent LLD in the last 90 days?"
- "What files changed in the same commit that last modified `recovery.c`?"
- "Show me all commits touching pi-agent source files since the last release tag."

These are Cypher traversals on the `TOUCHES` edges without any additional indexing.

---

## Parser Pipeline

For each ingested file the pipeline runs these stages in order. Any stage that fails halts ingestion for that file and emits a structured error — it does not silently continue.

```
1. Discover docs
   └── Tier 1: walk docs/arrows/index.yaml; collect registered LLD/spec/hld paths
   └── Tier 2: scan docs/ for .md files not already discovered; infer doc_type + feature from path
   └── Tier 3: docs with unresolved feature → doc_type: unregistered
   └── apply ignore rules (same as SI-DISC-002)

2. Resolve metadata
   └── for each doc, merge: inferred metadata ← frontmatter overrides
   └── look up modules/source_files/test_files from registries (for Tier 1 + 2 docs)

3. Validate references
   └── feature slug exists in feature registry (skip for unregistered docs)
   └── module slugs exist in module registry
   └── error signature slugs exist in error registry
   └── source_files and test_files exist on disk (missing → warning + confidence penalty)

4. Parse MODOK blocks
   └── extract structured facts from fenced modok blocks in body
   └── route each block fact at score=1.00 (verified; bypasses confidence model)

5. Extract headings
   └── parse H2/H3 headings as DocSection nodes
   └── write DESCRIBED_BY edges from Feature → DocSection
   └── unregistered docs: DocSection nodes written; no DESCRIBED_BY edge (no Feature)

6. Compute commit SHA
   └── git log --format=%H -1 -- <file_path>
   └── store on Doc node; null when file has no git history

7. LLM proposal pass (optional, --fix only)
   └── detect fields that could not be inferred and are not in frontmatter
   └── call LLM gateway propose_metadata(doc_path, inferred_metadata, missing_fields)
   └── call verifier: verify_proposal(proposal, missing_fields, inferred_metadata, registry)
   └── if any fields rejected and cegis_fix_enabled: one repair attempt (propose_metadata with repair_context)
   └── verify repaired proposal; accumulate valid_fields from both attempts
   └── default mode: write valid_fields to frontmatter override; warn per rejected field
   └── --strict mode: if any field rejected after repair, write nothing for this doc
   └── --emit-counterexamples: write YAML counterexample file to tests/fixtures/llm_gateway/
   └── --dry-run: print proposed patch, write nothing
   └── re-run stages 2–5 on updated metadata before writing to Quine

8. Write to Quine
   └── upsert nodes in dependency order
   └── write edges
   └── collect pending low-confidence facts in IngestionContext

9. End of run
   └── emit structured ingestion report (nodes written, pending count, duration, etc.)
   └── report unregistered doc count separately
   └── present pending low-confidence facts for interactive approval (--fix mode)
```

### Paths to ignore

```
.git/**         node_modules/**    bin/**         obj/**
dist/**         build/**           coverage/**    .vs/**
.env            *.key              *.pem          *.pfx
```

### Node write order

Nodes are written in dependency order to avoid dangling edge references (though Quine permits shell nodes, writing in order keeps the graph clean):

1. `Project`
2. `ProductArea`
3. `Feature`
4. `Module`
5. `File`
6. `Doc`
7. `Commit` (git history pass — `TOUCHES` edges written after all `File` nodes exist)
8. `ErrorSignature`
9. `FailureMode`
10. `Risk`
11. `KnownIssue`
12. `Fix`
13. `CustomerIssue` → `ResolutionEvent`

## Confidence Model

The confidence model applies only to facts extracted from prose and markdown structure — file path mentions in body text, error strings inferred from paragraphs, features inferred from headings. Facts declared explicitly in frontmatter or fenced MODOK blocks are always verified (1.00) by definition; they are hand-authored, schema-validated metadata and bypass scoring entirely.

The parser assigns a confidence band to each prose-extracted fact before writing it to Quine. Only facts at or above the `verified` threshold (0.90) are written automatically. Facts in `strong` (0.75–0.89) are written with a `confidence_low` / `confidence_high` property on the node. Facts below 0.75 are surfaced as warnings and require explicit approval before writing.

### Scoring

```python
def confidence_band(base, boosts=None, penalties=None, uncertainty=0.06):
    score = base + sum(boosts or []) - sum(penalties or [])
    score = max(0.0, min(1.0, score))
    return {
        "score": round(score, 3),
        "low": round(max(0.0, score - uncertainty), 3),
        "high": round(min(1.0, score + uncertainty), 3),
    }
```

### Base scores and adjustments

| Signal | Base / Adjustment |
|---|---|
| `file_path_regex` match | 0.85 |
| `markdown_link` to file | 0.88 |
| `quoted_error_string` | 0.82 |
| `symbol_pattern` | 0.65 |
| `heading_topic_match` | 0.70 |
| file exists on disk | +0.12 |
| appears in heading or MODOK block | +0.08 |
| appears multiple times | +0.05 |
| matches doc type context | +0.05 |
| multiple file matches | −0.20 |
| file not found on disk | −0.15 |
| ambiguous common word | −0.25 |
| generated or ignored path | −0.30 |

### Confidence thresholds

| Band | Range | Action |
|---|---|---|
| Verified | 0.90–1.00 | Write automatically |
| Strong | 0.75–0.89 | Write with confidence properties on node |
| Tentative | 0.55–0.74 | Surface as warning; require approval |
| Weak | 0.35–0.54 | Do not write; log for LLM proposal |
| Ignored | 0.00–0.34 | Discard |

## LLM Proposal Pass

The LLM gateway is invoked only when a doc is missing required metadata fields after the mechanical parse. It is never the primary parser.

### Caller responsibilities (ingestion pipeline)

1. Detect missing required fields by comparing present frontmatter keys against the doc type registry.
2. Call `gateway.propose_metadata(doc_path, frontmatter, missing_fields)`.
3. Call `verifier.verify_proposal(proposal, missing_fields, frontmatter, registry)` — a pure function in `modok/ingestion/verifier.py`.
4. If any fields are rejected and `cegis_fix_enabled = true`: build counterexamples from `rejected_fields`, call `gateway.propose_metadata(..., repair_context=counterexamples)` once.
5. Verify the repaired proposal. Accumulate `valid_fields` from both the initial and repair passes (a field that passed initially stays accepted even if the repair call omits it).
6. Apply the result per mode:
   - **Default (`--fix`)**: write `valid_fields` to doc frontmatter. Emit a structured warning per `rejected_field`. Ingestion continues.
   - **`--fix --strict`**: if any field remains rejected after repair, write nothing for this doc. Emit a structured error. Ingestion continues for other docs (exit `3` at end of run).
   - **`--fix --dry-run`**: print proposed patch and validation result. Write nothing. Always exits `0`.
   - **`--fix --emit-counterexamples`**: write a YAML counterexample file to `tests/fixtures/llm_gateway/` for each rejected field (both passes). File named `{doc_slug}_{iso_timestamp}.yaml`.
7. Re-run the mechanical parser on the updated frontmatter before writing to Quine.

Without `--fix` (default): no LLM calls are made. Missing fields are surfaced as warnings only. Source files are never mutated. CI runs are always safe without `--fix`.

In non-interactive mode (`sys.stdin.isatty()` returns `False`): all LLM proposal passes are suppressed, including the repair attempt. A single warning is emitted to stderr. See CLI-INGEST-004.

The LLM never writes to Quine directly. When `--fix` is used, it writes to the doc file; the mechanical parser then validates and writes to Quine.

## Output

Every ingestion run emits a structured report:

```
Ingestion complete
  Docs processed:  24
  Docs unchanged:  19
  Docs deleted:    1
  Nodes written:   312
  Edges written:   487
  Edges reconciled: 3
  Warnings:        2
    - docs/lld/shtp.md: source_file 'agent/src/old_shtp.c' not found on disk
    - docs/lld/shtp.md: feature 'shtp-v1' not in feature registry
  Errors:          0
  LLM proposals:   0
  Pending items:   1
  Files ignored:   8
  Files skipped:   3
  Duration:        1.3s
```

Warnings do not halt ingestion. Errors do.

## Incremental Reconciliation and Deleted-Document Detection (M3.2)

*Diagnostic plane. `MODOK-Evolution-Plan.md` § M3.2, driven by the M3.1 audit's confirmed gaps: no change-detection before processing, no stale-`DocSection` removal on heading rename/deletion, no deleted-document detection. See `docs/adr/` two-plane ADRs for why this stays entirely inside `src/modok/ingestion/` — no controller-plane involvement.*

**Skip-unchanged via content hash.** Every doc's raw content is hashed (`sha256`) before any parsing work. For a registered doc, the hash is stored on its own `File` node (`idFrom('file', project_slug, doc_path)`) — the node `_write_nodes_and_edges` already creates for the doc itself. For an unregistered doc, the hash is stored on its `Doc` node. Before reprocessing, the stored hash is read back and compared; an exact match skips the doc entirely for this run (no re-parse, no re-upsert, no edge reconciliation — unchanged content cannot have changed headings). A doc without a feature slug has no `File` node to carry a hash and is therefore never skipped — a known, narrow limitation, not a correctness gap (it is simply never optimized, always reprocessed, same as before M3.2).

**Stale-edge reconciliation, not stale-node deletion.** A heading rename or removal changes which `DocSection` nodes a doc currently describes. M3.1 found `replace_edges_by_parts` unsuitable used naively here: it deletes *all* edges of a type from its source node, but a `Feature` can have `DESCRIBED_BY` edges contributed independently by more than one doc (its HLD, LLD, and spec each contribute headings). M3.2 resolves this by reading the `Feature`'s **complete current** `DESCRIBED_BY` target set first, splitting it into "contributed by this doc" (dropped) and "contributed by any other doc" (retained unconditionally), then calling `replace_edges_by_parts` once with retained + this-doc's-current-headings as the full target list. This is the existing primitive, used correctly: because it deletes everything from the source first and recreates only the given list, there is no duplication risk, and no doc's contribution is touched except the one being reconciled. The underlying `DocSection` node is never deleted — only the edge pointing to it — consistent with "graph cleanup starts non-destructive" and the audit's finding that no code in this codebase has ever deleted a Quine node.

For the unregistered-doc path, the same idea applies to `Doc -[HAS_SECTION]-> DocSection`, but simpler: the source node (`Doc`) is already uniquely keyed by `doc_path`, so there is no cross-doc retention step — the full target list for a given run *is* that doc's current heading set.

**Deleted-document detection.** `run_ingestion` already knows, from this run's `discover_docs` call, the complete current set of doc paths on disk. Querying Quine for `DISTINCT DocSection.doc_path` for the project gives the complete set of doc paths Quine currently has evidence for. Any path in the graph's set but not in this run's discovered set is a deleted (or renamed-away) document — mirroring `reconcile_deleted_tickets`'s discipline of a full, unfiltered sweep being the only way to positively confirm absence (an incremental/since-filtered check can only prove presence, never confirm deletion). For each such path: its `File` or `Doc` node (whichever exists) is flipped to `status="deleted"` — the exact `CustomerIssue.status`/`RootCauseEscalation.status` precedent, never a node delete — and its `DocSection` edges are reconciled down to the empty set via the same mechanism above (a deleted doc describes zero current headings).

**Module layout** (`src/modok/ingestion/doc_reconciliation.py`):

```python
def compute_content_hash(content: str) -> str: ...
async def get_stored_content_hash(client, node_parts: tuple[str, ...]) -> str | None: ...
async def reconcile_described_by(client, project_slug, feature_slug, doc_path, current_heading_slugs) -> int: ...  # returns edges removed
async def reconcile_has_section(client, project_slug, doc_path, current_heading_slugs) -> int: ...
async def detect_deleted_docs(client, project_slug, discovered_doc_paths: set[str]) -> list[str]: ...
async def mark_doc_deleted(client, project_slug, doc_path) -> None: ...
```

`pipeline.py` integration: `ingest_doc` and `ingest_doc_unregistered` each compute the content hash immediately after reading the file, compare against the stored value, and return early on a match (counted in the ingestion report as `docs_skipped_unchanged`, distinct from `docs_processed`). `_write_nodes_and_edges`'s `DocSection` loop (SI-HEAD-001/002) now ends with a single `reconcile_described_by` call instead of writing one `DESCRIBED_BY` edge per heading inline; `ingest_doc_unregistered` is restructured the same way for `HAS_SECTION`. `run_ingestion` calls `detect_deleted_docs` once, after both the registered and unregistered loops, using the union of paths from both result lists as the discovered set; `mark_doc_deleted` is called for each path found missing.

**What this does not attempt.** Heading-level rename tracking (recognizing that a renamed heading is "the same" section under a new slug) is out of scope — a `DocSection`'s identity is its `heading_slug`, derived from heading text; a rename produces a new logical ID and orphans the old one, reconciled away as above. Source-file lifecycle (a `File` node for actual source code, as opposed to a doc's own `File` node) is explicitly out of scope — `status` only gets set on doc-identified nodes (those with at least one `DocSection.doc_path` match), never on a `File` node reached only via `source_files`/`test_files`. Orphaned `DocSection` nodes themselves (edges removed, node still present) are not reported or pruned here — that is M3.3's job, read-only in its own milestone slice.

## Retention Reporting (M3.3)

*Diagnostic plane. `MODOK-Evolution-Plan.md` § M3.3: reporting-only orphan/retention previews, distinguishing a reconstructable repository index from historical investigation/trigger evidence. No pruning is enabled in this milestone — "graph cleanup starts non-destructive."*

**Why orphans exist at all, after M3.2.** M3.2's reconciliation deliberately removes only the *edge* to a `DocSection` whose heading was renamed or removed (or whose whole doc was deleted) — never the `DocSection` node itself (see § Incremental Reconciliation above). The node persisting with zero incoming edges is the expected, intentional result, not a bug. M3.3 makes that residue visible instead of letting it accumulate silently.

**What "orphaned" means here, precisely.** A `DocSection` is orphaned when no `Feature` has a `DESCRIBED_BY` edge to it *and* no `Doc` has a `HAS_SECTION` edge to it. `find_orphaned_doc_sections` (`src/modok/ingestion/retention_report.py`) computes this with three plain scans — all `DocSection`s for the project, every current `DESCRIBED_BY` target, every current `HAS_SECTION` target — and a set difference in Python, the same style as `detect_deleted_docs` (M3.2) and `reconcile_deleted_tickets`, rather than relying on Quine's `OPTIONAL MATCH` support for a "no incoming edge" pattern.

**Reconstructable index vs. historical evidence — the boundary this milestone stays inside.** `File`, `Doc`, `DocSection`, `Feature`, and `Module` are *reconstructable*: every fact they carry is re-derived from the current repository by re-running ingestion, so a future pruning decision about them only risks re-ingestion cost, never information loss. `CustomerIssue`, `KnownIssue`, `Fix`, `ResolutionEvent`, `Investigation`/`InvestigationMilestone`/`FileEscalation`/`RootCauseEscalation`, `WorkflowRun`/`WorkflowJob`/`WorkflowJobStep`/`TestExecution`/`TestFailure`, and the `Dependency*` node family are *historical evidence* — each represents something that happened once (a ticket was filed, a CI run occurred, an investigation reached a conclusion) and cannot be reconstructed from the repository's current state if lost. `find_orphaned_doc_sections` only ever scans the first group; this milestone does not define, and does not need, an orphan concept for the second group at all — retention policy for grow-only historical evidence (flagged as an M3.1 finding, out of M3.2/M3.3's doc-focused scope) is a separate, later decision with its own justification, not something this reporting mechanism should pre-empt.

**No pruning implemented.** `find_orphaned_doc_sections` and the `modok retention-report` CLI command are read-only: they report counts and identities, and modify nothing. This satisfies the Evolution Plan's requirement that any *tested cleanup* (not present in this milestone at all) would need measured justification and an explicit backup step before being enabled — there is nothing here to justify yet, by design.

## Per-Project Metrics (M3.7)

*Both planes. `MODOK-Evolution-Plan.md` § M3.7: node/edge counts, stale references, ingestion writes, disk/RSS, packet token distribution, retrieval latency — measured against the real enrolled project (`stagehand`), read-only, same pattern as M0.3.*

**What `modok metrics --project {slug} [--json]` measures (diagnostic plane, this LLD's scope).** Node counts by type and edge counts by type, both scoped to the project (`src/modok/ingestion/metrics.py`, reusing M3.3's `find_orphaned_doc_sections` for the stale-reference count). All three are plain `MATCH`/`RETURN count(...)` queries — read-only, nothing written, same discipline as every other reporting mechanism this milestone built.

**What this command does not measure, and why that's a separate, non-CLI benchmark.** Disk/RSS belong to the Quine *process*, not the graph data — measured the same way M0.3 did, by starting Quine, running `du`/`ps` against its real PID, and stopping it afterward, not by a new always-on monitoring feature. Retrieval latency (M3.4's `compile_context`) and packet token distribution (M3.5's `pack_work_packet`) are controller-plane concerns with no CLI surface of their own yet; they were measured directly via Python against the real `stagehand` repository and ticket set for this milestone's gate, the same "start read-only, measure, stop" discipline, not a new permanent benchmarking tool — building one before a second caller needs it would be exactly the unwarranted-complexity this project has consistently avoided.

**Real measurement results (captured this milestone, against the real enrolled `stagehand` project):**

| Metric | Value | Notes |
|---|---|---|
| Total nodes | 3,210 | Unchanged since M0.3's snapshot — no re-ingest has run against `stagehand` since. |
| Total edges | 3,898 | Unchanged since M0.3's snapshot, for the same reason. |
| Orphaned `DocSection`s | 0 | Expected: M3.2's reconciliation has not yet been exercised against a real edit to `stagehand`'s docs. |
| Quine on-disk size | 17 MB | M0.3 measured 18 MB; effectively unchanged. |
| Quine JVM RSS | 1.6 GB | M0.3 measured ~988 MB; point-in-time variance (JVM warm-up/GC state), not a regression — same caveat M0.3 itself noted about single-sample RSS readings. |
| `compile_context` latency | 1.55–1.72s (n=2, avg 1.65s) | Measured against two real tickets whose anchor resolution needed no local LLM call. Three other real tickets could not be measured — the local oMLX backend (`127.0.0.1:8000`) was not running at measurement time; this is an environment-availability fact, not a MODOK defect, and is reported rather than worked around. |
| Work-packet "required" token total | ~147,500 tokens per ticket (two tickets measured, each with 24 required references) | **The real finding of this measurement**, below. |

**The real finding: "every rung 1–2 reference is required" does not scale to whole-file inclusion.** M3.5's packer treats every reference from the anchor/LID-registry rungs as required, and a `File`/`TestFile` reference (unlike a `DocSection`, which is line-range-sliced) is read in full. Against real `stagehand` tickets, two single markdown docs (`docs/specs/client-ui-pyside6-specs.md`, `docs/llds/client-ui-pyside6.md`, ~24,900 and ~24,843 tokens respectively) accounted for roughly a third of a 147,534-token required-evidence total by themselves — comfortably exceeding a typical small-model context budget on their own, before any other evidence is even considered. Packing against this project with the realistic budgets actually tried (8,000, 32,000, even 60,000 tokens) raised `WorkPacketTooLargeError` every time — correctly, per the spec (CTRL-WP-003), but it demonstrates that the current required/optional split (every anchor/registry reference required, only MAPS/LAPS optional — see `docs/llds/ctrl-work-packet.md`) is too coarse once real, large documentation files are in play. This is recorded as a residual gap for M3.5's own Decisions & Alternatives (a "weighted/ranked reference priority" was already flagged there as deferred, pre-emptively, before this measurement confirmed it's needed) rather than fixed reactively here — M3.7's job is to measure and report honestly, not to re-open M3.5's design mid-report.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Metrics scope at M3.7 | Node/edge counts + orphan count via one CLI command; disk/RSS/latency/packet-size via direct one-time measurement, not new tooling | A single `modok metrics` command that also shells out to measure disk/RSS and invokes the controller to measure latency/packet size | Disk/RSS belong to a process lifecycle the diagnostic-plane CLI doesn't own (`modok quine start`/`stop` already does); controller-plane latency/packet metrics would require the CLI to depend on `modok_controller`, inverting the two-plane boundary (ADR-0001) for a measurement convenience |
| Orphan detection mechanism | Three plain scans + Python set difference | `OPTIONAL MATCH` for a "no incoming edge" pattern in one query | Matches M3.2/`reconcile_deleted_tickets`'s existing style exactly; `OPTIONAL MATCH` is used elsewhere in this codebase (`recall.py`) so it was a real option, but the plain-scan style keeps this module's test surface (and its `FakeGraphClient` support) consistent with everything else just written in M3.2 |
| Pruning in M3.3 | Not implemented at all | A pruning function gated behind a flag, off by default | A flag that exists but defaults off is still a path toward enabling it without the "measured justification" step the Evolution Plan requires; not building it yet is the more honest non-destructive stance |
| Scope: reconstructable nodes only | `DocSection` (via `File`/`Doc` ownership) exclusively | A generic orphan-detector parameterized over node type, covering historical-evidence types too | Historical-evidence types are grow-only by design (M3.1 finding) and have no reconstructable-from-source fallback; building a generic mechanism now would invite applying it somewhere the "orphan" concept doesn't actually mean "safe to eventually prune" |
| Unchanged-doc skip mechanism | SHA-256 content hash stored on the doc's own node (`File`/`Doc`), compared before reprocessing | File mtime; separate manifest DB; always reprocess | Content hash is immune to touch-without-edit (mtime) and needs no new durable store (pointer-first: the hash lives on the node it already describes) |
| Stale `DESCRIBED_BY` edge removal | Read `Feature`'s full current target set, retain other docs' contributions, rebuild via existing `replace_edges_by_parts` | A new per-doc-scoped `DELETE` Cypher query; a new "owner" property on each edge | Reuses an already-correct, already-tested primitive instead of inventing new deletion semantics; naive `replace_edges_by_parts` was rejected specifically because it does not account for multiple docs contributing to one `Feature` |
| Deleted-document detection | Full discovery-set diff against `DISTINCT DocSection.doc_path`, once per `run_ingestion` call | Track a separate "last seen" timestamp per doc; rely on git deletion events | Mirrors `reconcile_deleted_tickets`'s existing, already-accepted full-sweep pattern; no new tracking state needed beyond what's already in the graph |
| Deleted/renamed doc disposition | Flip `status="deleted"` on the existing `File`/`Doc` node; never delete the node | Delete the node; leave it untouched with no signal | Matches the `CustomerIssue`/`RootCauseEscalation` status-flip precedent exactly; "graph cleanup starts non-destructive" forecloses node deletion in this milestone |
| Orphaned `DocSection` nodes after edge removal | Left in place, unreported, deferred to M3.3 | Delete immediately; report immediately | M3.2's scope is reconciliation correctness, not retention policy; M3.3 is the user-specified home for reporting-only previews |
| Doc discovery model | Three-tier: arrow index → path inference → unregistered | Frontmatter-required; LLM-parsed discovery | Arrow index is already maintained for LID workflow; path inference covers the 90% case; unregistered surfaces gaps without blocking ingestion |
| Frontmatter role | Override only; no fields required when convention applies | Always required; always optional | Required frontmatter was duplicating data already in the arrow index and registries; making it override-only eliminates that maintenance burden while keeping explicit control available |
| Unregistered doc type | Ingest as bare Doc node; surface in report | Skip silently; error; require frontmatter | Silent skip hides gaps; errors block ingestion for legitimate WIP docs; unregistered keeps graph complete and makes the gap visible |
| Git history scope | Only commits touching registered source/doc files | All commits; no filter | Unfiltered history includes infra noise (lock files, CI, tooling) that adds volume without adding diagnostic value; registered-file filter keeps commits relevant to the feature graph |
| Git history lookback | Default 6 months / 500 commits; `--full` for bootstrap | Fixed window; unlimited always | Unlimited on first run can be slow for old repos; default window captures recent history immediately; `--full` is a deliberate one-time operation |
| Git history update trigger | Post-commit hook (incremental, one commit per trigger) | Batch on each ingest run; manual only | Hook-driven incremental keeps history current automatically; batch re-import on every ingest run adds latency for no benefit after initial import |
| Commit filter — change types | A, C, M, R (added, copied, modified, renamed) | All changes including D | Deleted files leave no current artifact to traverse from; including D adds `TOUCHES` edges to non-existent File nodes; easier to omit D and let history emerge from surviving files |
| Trigger model | git post-commit hook, opt-in via `modok init` | Manual only; CI/CD only | Hook gives automatic local sync without CI infrastructure; opt-in avoids surprising repos that don't want it |
| Hook install on existing hook | Append MODOK section; replace if section exists | Overwrite; error if hook exists | Hooks are composable shell scripts; appending is the standard pattern and never loses existing tooling |
| Commit SHA source | `git log --format=%H -1 -- <file>` | Embedded in YAML; git hook env var `$GIT_COMMIT` | File-level SHA is always derivable without hook env; works for manual ingest runs too |
| Dirty working tree on manual ingest | Warn and complete | Block; silently use stale SHA | SHA is diagnostic metadata not a key; blocking is too disruptive for iterative doc editing |
| LLM write-back to doc | Opt-in via `--fix`; read-only by default | Always write-back; never write-back | Default read-only keeps CI safe; `--fix` enables the iterative proposal workflow for developers |
| LLM writes to doc, not Quine | LLM proposes → human approves → doc updated → parser writes Quine | LLM writes Quine directly; human reviews Quine nodes | Keeps Quine's write path mechanical; approved proposals become durable doc metadata that survives re-ingest |
| Verifier ownership | `modok/ingestion/verifier.py` | `modok/llm/verifier.py` | Verifier needs registry access (slug validation, enum values); gateway is stateless and registry-unaware; putting verifier in ingestion keeps the dependency flow clean |
| Partial field acceptance | Default: accept valid fields, warn per rejected | All-or-nothing only | All-or-nothing forces manual fix for any rejection; field-level acceptance lets easy fields land while hard ones re-surface naturally on next run; `--strict` preserves all-or-nothing for those who want it |
| `--strict` mode | Reject entire proposal if any field fails | Always all-or-nothing; always field-level | Gives callers explicit control; default is forgiving for interactive use; strict is appropriate for CI or audited ingestion |
| Counterexample emission | `--emit-counterexamples` flag writes YAML to `tests/fixtures/llm_gateway/` | Always emit; never emit; separate command | Optional flag keeps normal `--fix` output clean; emitting directly to the fixture path feeds the offline eval corpus without a separate step |
| Confidence model scope | Prose/structure extraction only; MODOK blocks always verified (1.00) | Apply scoring to all facts including explicit blocks | Explicit hand-authored metadata is always trusted; scoring prose inference is where the model adds value |
| Fail loudly on invalid references | Error + halt for that file | Warning + continue; auto-create missing registry entries | Dangling references in the graph corrupt retrieval; better to catch at ingest than debug at query time |
| Confidence threshold for auto-write | 0.90 (verified) | 0.75 (strong); 1.00 (only explicit) | 0.90 catches explicit metadata with minor uncertainty; avoids writing weak inferences as facts |
| Registry location | In-repo `registries/` directory, version-controlled | `~/.modok/projects/{slug}/registries/` (machine-local) | Registries are source-of-truth metadata; they belong with the code and docs they describe, not in machine-local state |
| Node write order | Dependency order (Project → Feature → ... → ResolutionEvent) | Unordered; edge-first | Keeps graph clean even though Quine permits shell nodes; easier to debug partial ingest runs |

## Open Questions & Future Decisions

### Resolved
1. ✅ Ingestion trigger — git post-commit hook, opt-in via `modok init`.
2. ✅ Hook install on existing hook — append MODOK section, replace if already present.
3. ✅ Commit SHA tracking — required on `Fix` and `ResolutionEvent`; optional on `KnownIssue`.
4. ✅ Dirty working tree — warn and complete; do not block.
5. ✅ LLM role — proposer only; write-back to doc is opt-in via `--fix`; never writes to Quine directly.
6. ✅ Confidence model scope — prose/structure extraction only; MODOK block content always verified (1.00).
7. ✅ Registry location — in-repo `registries/` directory, version-controlled.
8. ✅ Frontmatter role — override only; three-tier discovery makes frontmatter optional for convention-following docs.
9. ✅ Git history scope — registered source/doc files only; default 6 months / 500 commits; `--full` for bootstrap.
10. ✅ Incremental ingestion (M3.2) — content-hash skip for unchanged docs, stale-`DESCRIBED_BY`/`HAS_SECTION` edge reconciliation on heading rename/removal, and full discovery-set-diff deleted-document detection. See § Incremental Reconciliation and Deleted-Document Detection (M3.2).

### Deferred
1. **Edge write order within a node** — SI-WRITE-001 mandates node write order; edge writes within a single node's context follow the order of the edge vocabulary table in the Quine client LLD. Not specified further; deterministic by construction from the model.
2. **Property caching risk** — SI-WRITE-003 requires full node re-upsert on re-ingest. The guard is that node objects must always be regenerated from the current doc, never cached from a prior parse. Enforce in code review, not in a spec.
3. **CI/CD sync to Mac mini** — when the Mac mini becomes the shared instance, a CI step will push ingestion runs to it. Mechanism (SSH + modok CLI, or a MODOK HTTP ingest endpoint) TBD.
3. **Multi-repo projects** — a project whose docs and code span multiple repos. Registry paths and file validation would need to be repo-relative. Deferred until a concrete case arises.
4. **LLM proposal review UX** — the CLI review prompt is one field at a time. For docs with many missing fields this could be slow. A batch review mode (show all proposals, approve/reject interactively) may be needed.
5. **Git commit filter — test_files** — SI-GIT-004's registered-file filter covers `source_files` and arrow doc paths but not `test_files`. Commits that add or modify tests are currently invisible to the feature graph. If queries like "what commits added tests for pi-agent?" are needed, add `test_files` paths to the filter scope.
6. **Unified `HAS_SECTION` traversal for registered docs** — unregistered docs use `Doc -[HAS_SECTION]-> DocSection`; registered docs use `Feature -[DESCRIBED_BY]-> DocSection`. These are two different traversal patterns to reach a `DocSection`. If a caller needs to find all sections for a given doc file regardless of registration status, add `File -[HAS_SECTION]-> DocSection` edges to registered doc ingestion to unify the pattern.

## References

- `docs/llds/quine-client.md` — write primitives used by this layer
- `docs/llds/llm-gateway.md` — LLM proposal interface; the ingestion pipeline must catch `LLMResponseError` and `LLMUnavailableError` from `propose_metadata` and emit a structured warning rather than halting the run (SI-LLM-003, LLM-META-004)
- `docs/llds/ingestion-pipeline-notes.md` — pre-draft notes
- `docs/testing-standard.md` — test level conventions
- `docs/modok-setup-brainstorm.md` §5 — original parser design
- `MODOK-Evolution-Plan.md` § M3.2 — incremental reconciliation requirements driving the section above
- `src/modok/ingestion/github.py` `reconcile_deleted_tickets` — the status-flip and full-sweep precedent M3.2's deleted-document detection mirrors
