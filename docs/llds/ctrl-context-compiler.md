# Controller: Context Compiler — LID-First Selection & Retrieval Ladder (M3.4 + M3.6)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M3.4: "match issue anchors and affected feature, traverse arrows and existing graph, resolve current spec text and relevant code/tests from Git... include MAPS/LAPS references when present. Explicitly mark unresolved or stale references." § M3.6: "a controlled retrieval ladder: known anchors → LID registry → graph neighbors → bounded text search → targeted model interpretation if genuinely needed. No default vector index."*

## Context and Design Philosophy

M3.4 and M3.6 are one pipeline, not two: "LID-first context selection" *is* the ladder described in M3.6, not a separate mechanism. This module implements it as one function, `compile_context`, with the ladder as its internal strategy — each rung reuses an M2.2 capability that already exists, through the same CLI/JSON boundary (ADR-0002) the controller has used since M1.2b. No new path into the diagnostic plane is introduced.

**The ladder, concretely, rung by rung:**
1. **Known anchors** — `quine_retrieve(project_slug, ticket_id)`. The diagnostic plane's existing Diagnostic Retrieval Engine already does feature/anchor matching, scored-candidate ranking, and known-issue/prior-fix lookup — this rung is free, not rebuilt.
2. **LID registry** — `lid_recall(project_slug, feature_slug=...)` for each feature named in rung 1's `affected_areas`. Confirmed directly against the ingestion pipeline's actual schema (`src/modok/ingestion/pipeline.py`) before writing this LLD: a `Feature` node has a direct `DESCRIBED_BY` edge to each of its `DocSection` nodes (HLD/LLD/spec text, carrying `doc_path`, `doc_type`, `line_start`/`line_end`) and an `IMPLEMENTED_BY` edge to its `Module`, which in turn has `DEFINED_IN` edges to `File`/`TestFile` nodes — `recall`'s one-hop traversal surfaces the `DocSection`/`File` set this rung needs directly.
3. **Graph neighbors** — already folded into rung 1's result (`relevant_files`, `relevant_tests`, `known_issues`, `prior_fixes`, `scored_candidates` are exactly "graph neighbors" the DRE already traversed) and rung 2's result (the recalled feature's connected nodes). No separate traversal call is needed for this rung — it would just be re-fetching what rungs 1–2 already returned.
4. **Bounded text search** — `text_search`, used only as a fallback when a specific need (e.g. "where is X implemented") produced nothing from rungs 1–3.
5. **Targeted model interpretation** — **not built in this milestone.** M4 is "first local AI worker"; introducing a model call here, ahead of that milestone, would be exactly the "additional LLM call... unless demonstrably necessary" this review was told to avoid. The ladder's data type has a slot for this rung (`CompiledContext.model_interpretation_used: bool`, always `False` in M3) so M4 can add it later without reshaping the type.

**Resolving current text from Git, not from the graph.** A `DocSection`'s `heading_text`/`line_start`/`line_end` describe *structure*, not necessarily current *content* — Quine's graph can lag behind the actual file. Every reference this module resolves re-reads the file at the pinned revision via M2.2's `read_file`, slicing to the recorded line range, rather than trusting any text the graph might have cached. If the file is gone, or the recorded line range no longer makes sense against the file's current length, the reference is marked `stale` — never silently served as if still current.

## Module Layout

```python
@dataclass(frozen=True)
class ContextReference:
    kind: str          # "hld" | "lld" | "spec" | "code" | "test" | "maps" | "laps"
    path: str
    status: str        # "resolved" | "stale" | "unresolved"
    excerpt: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    reason: str | None = None   # set when status != "resolved"

@dataclass(frozen=True)
class CompiledContext:
    project_slug: str
    ticket_id: str
    pinned_commit: str
    affected_features: tuple[str, ...]
    references: tuple[ContextReference, ...]
    model_interpretation_used: bool = False   # always False in M3 -- see above
    issue_summary: str = ""   # M4.2 addition: rung 1's issue.summary text, for the worker-adapter prompt's objective

class ContextCompilationError(Exception):
    """Raised only when the top-level anchor lookup itself fails (e.g. the
    ticket doesn't exist) -- never for an individual stale/unresolved
    reference, which is recorded in the result instead."""

def compile_context(
    project_slug: str,
    ticket_id: str,
    repo_path: Path,
    *,
    quine_retrieve_fn: Callable[[str, str], CapabilityResult] = quine_retrieve,
    lid_recall_fn: Callable[..., CapabilityResult] = lid_recall,
    read_file_fn: Callable[..., CapabilityResult] = read_file,
    text_search_fn: Callable[..., CapabilityResult] = text_search,
) -> CompiledContext: ...

def request_followup_context(
    compiled: CompiledContext,
    path: str,
    repo_path: Path,
    *,
    read_file_fn: Callable[..., CapabilityResult] = read_file,
) -> ContextReference: ...  # the "scoped follow-up" mechanism
```

`request_followup_context` is deliberately narrow: given an already-compiled context and one specific path, it resolves exactly that one additional reference (through `read_file`, with the same stale/unresolved marking) — not a general "ask for more" API a caller could use to bypass the ladder's boundedness.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Rung 3 ("graph neighbors") | No separate call — already present in rungs 1–2's results | A dedicated graph-traversal capability call | `quine_retrieve`'s `DebugPacket` and `lid_recall`'s one-hop result already *are* the graph-neighbor data this rung describes; a third call would just re-fetch the same facts. |
| Content resolution | Re-read from Git at the pinned commit, always | Trust the graph's cached text (if any) | The graph stores structure (paths, line ranges), not guaranteed-current text; re-reading from Git is the only way to know a reference is actually current, and is what makes staleness detection possible at all. |
| Model-interpretation rung | Not built; a `False` flag reserves the slot | Build a minimal stub that always returns "not needed" | A stub capable of being flipped on is still a path into M4's territory ahead of M4 being reviewed; a boolean the type already carries needs no behavior to exist yet. |
| MAPS/LAPS references | Best-effort bounded glob for property-register/proof-shaped filenames near the feature's own paths; empty result is a normal outcome, not an error | Require the diagnostic plane to declare MAPS/LAPS paths explicitly | No project-wide convention exists yet for *where* a target project's MAPS/LAPS artifacts live; "when present" in the Evolution Plan's own wording already anticipates genuine absence being normal. |

## References

- `docs/llds/ctrl-readonly-capabilities.md` — every capability this module calls
- `docs/adr/0002-cli-json-service-boundary.md`
- `src/modok/ingestion/pipeline.py` — confirmed `DESCRIBED_BY`/`IMPLEMENTED_BY`/`DEFINED_IN` edge shapes directly before writing this LLD
- `docs/llds/ctrl-work-packet.md` (M3.5) — the consumer of `CompiledContext`
