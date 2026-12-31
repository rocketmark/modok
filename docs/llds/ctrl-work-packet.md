# Controller: Versioned Work Packet, Budgeter, Deterministic Packer (M3.5)

*Controller plane. `MODOK-Evolution-Plan.md` § M3.5: "Objective, acceptance criteria, pinned commit, allowed paths, narrow excerpts, spec/property/proof references, tools, output schema, verification commands. Counts the full request, reserves output/KV-cache headroom, fails/decomposes rather than silently dropping required evidence. Persisted pointer-first — closes CTRL-PROP-017's residual gap directly."*

## Context and Design Philosophy

`CompiledContext` (M3.4) is the raw material; `WorkPacket` is the bounded, budgeted, persistable unit a future execution step (M4+) actually consumes. This module sits strictly between them: it never calls a capability or touches the diagnostic plane itself — it only takes an already-compiled context and packages it.

**Why this closes CTRL-PROP-017's residual gap.** The M2 property register recorded CTRL-PROP-017 ("capability output artifacts stay outside Quine and bounded") as *trivially* true because nothing persisted a capability result yet — the claim held only by absence of a persistence path to violate it. `WorkPacket` is the first thing in this codebase that durably persists bounded excerpt content outside Quine (in `~/.modok/controller/run_state.db`, the same SQLite file M1 already uses for run state — ADR-0003). `save_work_packet` enforces a hard byte ceiling on the serialized row and raises rather than writing an oversized packet, so the "stays bounded" claim is now backed by a real, tested write path, not an absence argument.

**Pointer-first, with the one declared exception.** ADR-0007 is pointer-first for durable state generally, but names transient work packets as the one legitimate exception: bounded content is necessary for inference to happen at all. `WorkPacket.references` therefore legitimately carries excerpt *text* (not just pointers) — the discipline is the bound, not an absolute ban on content.

**No token-counting model call.** Budgeting uses a deterministic character-count heuristic (~4 characters per token, a standard rough approximation for English prose and code), never a tokenizer-model call — consistent with "avoid additional LLM calls unless demonstrably necessary." A heuristic can be wrong in either direction; it is intentionally conservative in neither direction specifically, but bounded-above by the packer's hard ceiling, so an underestimate fails safe (the real consumer still gets a bounded packet, just possibly smaller than the nominal budget) rather than failing unsafe (overflowing a model's real context window).

## Module Layout

```python
@dataclass(frozen=True)
class WorkPacket:
    schema_version: int
    packet_id: str
    run_id: str
    project_slug: str
    ticket_id: str
    pinned_commit: str
    objective: str
    acceptance_criteria: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    references: tuple[ContextReference, ...]
    spec_references: tuple[str, ...]
    tool_names: tuple[str, ...]
    output_schema: str
    verification_commands: tuple[str, ...]
    token_estimate: int
    created_at: str

class WorkPacketTooLargeError(Exception):
    """Raised when required evidence cannot fit within the token budget even
    after every optional/supplementary reference has been dropped. The
    packer fails loudly here rather than silently dropping required
    evidence -- splitting into multiple packets ("decomposes") is a named
    alternative in the Evolution Plan's own wording but is NOT built in
    this milestone; see Open Questions."""

def estimate_tokens(text: str) -> int: ...

def pack_work_packet(
    compiled: CompiledContext,
    *,
    run_id: str,
    objective: str,
    acceptance_criteria: tuple[str, ...],
    allowed_paths: tuple[str, ...],
    spec_references: tuple[str, ...],
    tool_names: tuple[str, ...],
    output_schema: str,
    verification_commands: tuple[str, ...],
    token_budget: int,
    reserved_output_tokens: int,
) -> WorkPacket: ...

def save_work_packet(packet: WorkPacket, *, max_bytes: int, path: Path | None = None) -> None: ...
def load_work_packet(packet_id: str, *, path: Path | None = None) -> WorkPacket | None: ...
```

**Required vs. optional references.** Every reference `compile_context` resolved from rungs 1–2 (anchors + LID registry) is required — it is the evidence the ladder determined this ticket actually needs. References of kind `"maps"`/`"laps"` (rung 4's best-effort lookup, "when present" in the Evolution Plan's own wording) are optional — droppable under budget pressure without raising. This is a deliberate, simple, binary split rather than a scored/ranked priority scheme; a finer-grained priority model is not justified by anything built so far.

**Packing algorithm:**
1. Render the packet's fixed fields (objective, acceptance criteria, allowed paths, spec references, tool names, output schema, verification commands) and estimate their tokens — this is overhead that exists regardless of which references make the cut.
2. `available = token_budget - reserved_output_tokens - fixed_overhead_tokens`. If negative, raise `WorkPacketTooLargeError` immediately — even an empty reference set doesn't fit.
3. Add every required reference, in `compiled.references` order, accumulating token cost. If a required reference does not fit, raise `WorkPacketTooLargeError` — this is the "fails ... rather than silently dropping required evidence" behavior.
4. Add optional (maps/laps) references, in order, skipping (not raising on) any that don't fit once the budget is exhausted.
5. `token_estimate` on the resulting packet is the real accumulated total, not the nominal budget.

**Pointer-first persistence.** `save_work_packet` serializes the packet (JSON) and refuses to write — raising, not truncating silently — when the serialized size exceeds `max_bytes`. The caller passes `max_bytes` derived from the same budget used to build the packet (e.g. `token_budget * 4` bytes, matching the character-per-token heuristic), so the enforced ceiling and the nominal budget stay the same order of magnitude by construction, not by coincidence. `load_work_packet` is the exact inverse — round-trips the same `WorkPacket`.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Token counting | Deterministic ~4 chars/token heuristic | A real tokenizer library; a model-based count | No tokenizer dependency needed yet, and a model call for counting tokens is exactly the kind of "additional LLM call" this milestone was told to avoid; the heuristic's imprecision is bounded by the packer's own hard ceiling |
| Required/optional split | Binary: everything from rungs 1–2 is required, MAPS/LAPS (rung 4) is optional | A scored/ranked priority model per reference | Nothing built so far produces a meaningful per-reference priority score; a binary split matches the Evolution Plan's own "when present" wording for MAPS/LAPS specifically |
| Overflow behavior for required evidence | Fail loudly (`WorkPacketTooLargeError`) | Silently truncate; decompose into multiple packets | Evolution Plan explicitly names "fails/decomposes" as the two acceptable behaviors and explicitly forbids silently dropping evidence; decomposition is real future scope (see Open Questions) but not justified by any current caller that would consume multiple packets yet |
| Persistence location | Same `run_state.db` SQLite file (new `work_packets` table) | A separate database file; a filesystem directory of JSON files | ADR-0003 already established one shared SQLite file for all controller durable state; a new file or directory would be a second storage mechanism without a reason |
| Persistence bound enforcement | Hard byte ceiling at write time, raise on violation | Truncate the packet to fit; store unbounded and rely on the packer having already bounded it | Relying solely on the packer's own correctness would make "stays bounded" untested at the persistence boundary itself -- exactly CTRL-PROP-017's residual gap; enforcing again at the write path is the actual close of that gap |

## Open Questions & Future Decisions

### Deferred
1. **Packet decomposition into multiple packets** — named as an acceptable alternative to failing in the Evolution Plan's own wording, not built here. Would need a real multi-packet consumer to justify the added complexity; none exists yet (M4 is the first candidate).
2. **Weighted/ranked reference priority** — the current required/optional split is binary. A future milestone with real usage data on which references actually mattered to a worker could motivate a scored model; premature now.

## References

- `docs/llds/ctrl-context-compiler.md` (M3.4/M3.6) — the producer of `CompiledContext`, this module's input
- `docs/adr/0003-sqlite-run-state.md` — why `run_state.db` is the one shared durable-state file
- `docs/adr/0007-pointer-first-execution-plane.md` — the pointer-first discipline and its one named exception (work packets)
- `docs/controller-property-register.md` § CTRL-PROP-017 — the residual gap this module closes
