# Controller: Worker Adapter — Deterministic Routing & Structured Patch Proposals (M4.2 + M4.3)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M4.2: "Use deterministic routing for one supported issue class. Start with Qwen for a scoped implementation; optionally Gemma for bounded classification/summarization when mechanical rules are insufficient." § M4.3: "Require structured patch proposals with base revision, allowed paths, references, and completion status. Reject unexpected paths, malformed output and stale revisions; never execute arbitrary shell emitted by a model."*

## Context and Design Philosophy

M4.2 and M4.3 are one pipeline: how the controller asks the model for a patch (routing + prompt construction) and how it validates what comes back are two halves of the same contract — the prompt's own "respond with exactly this JSON shape" instruction *is* the schema `patch_proposal.py` then enforces. Building them against two different implicit schemas would be a bug waiting to happen, so this LLD specifies both together, mirroring M3.4+M3.6's precedent.

**Routing is a constant, deliberately.** "Deterministic routing for one supported issue class" does not require a classifier — it requires that the choice of backend be fixed and auditable, not model-guessed. `invoke_worker` always calls `WORKER_BACKEND_NAME` ("local-mlx-qwen", M4.1's new backend entry). Gemma's "optional" classification/summarization role is left wired at the config level (the backend entry exists, `role="classifier"`) but **not invoked anywhere in M4's code** — nothing in this milestone's single issue class needs a classification step, and adding an unused call path would be exactly the "additional LLM call... unless demonstrably necessary" this project has been told to avoid repeatedly. If a second issue class is added later, routing becomes a real decision point; today it's a named constant.

**The model's response is data, never a permit.** `parse_patch_proposal` treats every field of the JSON object as untrusted input to validate, not as something to act on directly. A `diff` field is text; it is applied later by `git apply` (M4.4), never interpreted as a command. Validation is deliberately **stricter** than the diagnostic-plane gateway's own JSON handling: no bracket-scanning salvage of near-miss JSON (`modok.llm.gateway._extract_json`'s leniency), because a slightly-malformed doc-metadata proposal is low-stakes and a slightly-malformed code patch is not — and the controller cannot import that helper anyway (ADR-0001).

**Base-revision pinning is checked here too, not only in the Run Ledger.** The Run Ledger (M1) already re-checks authorization against the issue's current content hash at each call boundary (ADR-0009, CTRL-PROP-010). `parse_patch_proposal`'s `base_revision` check is a *different* pin: it confirms the model's response is actually about the exact commit `compile_context` pinned when building the `WorkPacket` it was given — catching the case where a long-running worker call outlives a worktree's own revision assumptions, independent of whether the *issue* has also changed.

## Module Layout

```python
# worker_adapter.py (M4.2)
WORKER_BACKEND_NAME: str = "local-mlx-qwen"
WORKER_ENABLE_THINKING: bool = False   # evidence-based default, M4.1

def build_worker_messages(packet: WorkPacket) -> list[dict]: ...

@dataclass(frozen=True)
class WorkerInvocation:
    raw_content: str
    model: str
    backend_name: str
    finish_reason: str | None
    usage: dict

def invoke_worker(
    packet: WorkPacket,
    *,
    backend_name: str = WORKER_BACKEND_NAME,
    enable_thinking: bool = WORKER_ENABLE_THINKING,
    max_output_tokens: int = 4000,
    timeout: float = 180.0,
    modok_call: Callable[..., dict] = call_modok_json,   # injectable, same DI convention as orchestrator.py
    write_input_file: Callable[[list[dict]], str] | None = None,
) -> WorkerInvocation: ...
```

```python
# patch_proposal.py (M4.3)
@dataclass(frozen=True)
class PatchProposal:
    schema_version: int
    base_revision: str
    completion_status: str   # "complete" | "needs_more_context" | "blocked"
    diff: str
    requested_path: str | None
    explanation: str

class PatchProposalError(Exception): ...

def parse_patch_proposal(raw_content: str, *, packet: WorkPacket) -> PatchProposal: ...
```

**The `messages` payload goes through a temp file, not argv.** `invoke_worker` writes the rendered messages to a JSON file and passes `--input-file <path>` to `modok llm-complete` (M4.1), the same reason `events`/`recall` pass project slugs as flags but never embed large content in argv — `WorkPacket` references can be tens of thousands of tokens, well past comfortable `ARG_MAX` territory. `write_input_file` is injectable for tests (no real disk I/O needed to verify routing behavior); the real default is a plain `tempfile.NamedTemporaryFile` write, no cleanup needed beyond normal OS temp-file lifecycle (these are small, short-lived, and contain only already-bounded `WorkPacket` content — not a pointer-first violation, since M3.5 already established work packets as the one legitimate bounded-content exception).

**`completion_status` and what each one requires.** The three values are mutually exclusive required-field combinations, not independent flags:
- `"complete"` — `diff` must be non-empty and every path it touches must be in `packet.allowed_paths`.
- `"needs_more_context"` — `requested_path` must be set (the one file the model wants next); `diff` must be empty. This is deliberately narrow: the model asks for exactly one more file, not an open-ended "give me more."
- `"blocked"` — `diff` must be empty; `explanation` carries why.

Any combination outside these three is rejected with a specific reason, never silently coerced into the nearest valid shape.

**Diff-path extraction is a small regex over unified-diff headers (`---`/`+++` lines), not a diff-parsing library.** It needs to answer exactly one question — "which paths does this diff touch?" — to check against the allowlist; a full diff AST is unneeded machinery for that question. `/dev/null` (new-file and delete markers) is excluded from the touched-path set correctly, since it is never itself an allowed or disallowed path.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Routing mechanism | A named constant (`WORKER_BACKEND_NAME`), always used | A real classifier call (Gemma) choosing worker vs. classification path | Only one issue class exists this milestone; a classifier call for a choice with one outcome is exactly the unneeded LLM call this project avoids on principle |
| Diff format | One unified diff string per proposal, git-apply compatible | Per-file `{path, new_content}` pairs | Unified diff is the format models are most practiced at producing correctly (it's the dominant format in their training distribution for this exact task); per-file full-content replacement would also silently discard the model's own understanding of *what changed*, which the diff format preserves for the explanation/audit trail |
| JSON leniency | Strict `json.loads`, reject on any failure | Reuse `modok.llm.gateway._extract_json`'s bracket-scanning salvage | Cannot reuse it anyway (ADR-0001 forbids importing `modok.llm.gateway`); and a salvage mechanism appropriate for low-stakes doc metadata is the wrong default for a code patch — stricter is the correct default here, not just the only available one |
| `needs_more_context` scope | Exactly one `requested_path` per response | A list of requested paths; free-text follow-up request | Mirrors M3.6's own "scoped follow-up" design (`request_followup_context` resolves exactly one path) — bounded, not an open invitation to ask for arbitrarily more context |
| Messages payload transport | Temp JSON file + `--input-file` | Pass messages as a CLI argument (JSON-encoded string) | `WorkPacket` content can be tens of thousands of tokens; argv has real OS-level size limits this would risk hitting |

## Open Questions & Future Decisions

### Deferred
1. **Gemma classification role** — config-level only (`role="classifier"`); no code path invokes it. Revisit when a second issue class actually needs a routing decision.
2. **Multiple `needs_more_context` round-trips** — this milestone handles exactly one follow-up request via `request_followup_context` (M3.6) before the orchestrator (M4.4) must decide retry vs. escalate; an unbounded back-and-forth isn't built and isn't obviously desirable (risks drifting toward "expanding blindly," which the Evolution Plan explicitly warns against).
3. **`enable_thinking=True` comparison** — M4.1 defaulted thinking off based on an output-budget problem, not a quality measurement. Whether thinking improves patch correctness at the cost of latency/tokens is a question M4.6's benchmarking could answer, not foreclosed here.

## References

- `docs/llds/ctrl-context-compiler.md` (M3.4/M3.6) — `WorkPacket`'s producer
- `docs/llds/ctrl-work-packet.md` (M3.5) — `WorkPacket`'s own shape and pointer-first persistence
- `docs/llds/llm-gateway.md` § Worker-Adapter Completion (M4.1) — the `complete()`/`modok llm-complete` boundary this module calls through
- `docs/adr/0001-controller-plane-separation.md` — why this module never imports `modok.llm.gateway`
- `docs/adr/0011-llm-gateway-reuse-and-cross-plane-resource-contention.md`
