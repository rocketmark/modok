# LLM Gateway

## Context and Design Philosophy

The LLM Gateway is MODOK's controlled boundary between mechanical graph operations and language model inference. Every LLM call in the system routes through this component.

Four uses exist:

1. **Ticket parsing** — convert freeform customer issue text into structured anchors (feature slugs, error signatures, symptoms, mentioned files).
2. **Metadata proposal** — suggest missing frontmatter fields for a doc when `--fix` is specified.
3. **Similarity proposal** — given a new CustomerIssue, suggest candidate KnownIssue matches with evidence anchors.
4. **Packet summary** — given a resolved debug packet (files, errors, symptoms, matched elements), produce a single diagnostic sentence naming the most specific available signal.

One rule governs all four: **the gateway returns proposals, never writes**. No gateway output touches Quine or doc files directly; the caller owns the write decision.

## Interface

The gateway exposes a single async function per use case:

```python
async def parse_ticket(raw_text: str, project_slug: str, ...) -> TicketParseResult
async def propose_metadata(
    doc_path: Path,
    frontmatter: dict,
    missing_fields: list[str],
    repair_context: list[dict] | None = None,   # counterexamples from prior failed attempt
) -> MetadataProposal
async def propose_similarity(issue: CustomerIssue, candidates: list[KnownIssueSummary]) -> list[SimilarityProposal]
async def summarise_packet(
    issue_text: str,
    module_slugs: list[str],
    error_signatures: list[str],
    symptoms: list[str],
    relevant_files: list[str],
    relevant_tests: list[str],
    matched_elements: list[str],
    recent_commits: list[dict],
    known_issues: list[str],
    backend: str = "local",
) -> str
```

`propose_similarity` requires the caller to pass `candidates` — a pre-fetched list of `KnownIssueSummary` structs (id, summary, error_signatures). The gateway does not query Quine; the Diagnostic Retrieval Engine fetches candidates and passes them in. This keeps the gateway stateless.

`summarise_packet` returns a single plain string (the one-sentence summary). `matched_elements` is a list of registered element names that were confirmed to match the ticket's symptom/error tokens; when present, the prompt instructs the LLM to name them explicitly in the summary.

```python
@dataclass
class KnownIssueSummary:
    known_issue_id: str
    summary: str
    error_signatures: list[str]
```

All four are thin wrappers around `_chat_completion(messages, response_format)`, which handles backend selection, retry, and timeout.

## Worker-Adapter Completion (M4.1)

A fifth use, added for M4 and architecturally distinct from the four above: **worker-adapter completion** — the controller plane's only sanctioned path into oMLX (ADR-0001: the controller never imports `modok.llm.gateway` directly; it calls the new `modok llm-complete --json` CLI, per ADR-0011). Unlike the four diagnostic uses, a worker-adapter call doesn't validate its own response against a fixed schema — "patch proposal" is an execution-plane concept, not something the diagnostic-plane gateway should know the shape of.

```python
async def complete(
    messages: list[dict],
    *,
    backend_name: str,              # must match a [[llm.backends]] `name=` field exactly
    max_tokens: int | None = None,
    enable_thinking: bool | None = None,
    temperature: float | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> WorkerCompletionResult   # content, backend_name, model, finish_reason, usage, reasoning_content
```

**Deterministic routing by name, not by list position.** `parse_ticket`/`propose_metadata`/etc. select backends via `backend="local"|"remote"|"auto"` — by *position* in the configured list, or by escalating through it. That's wrong for M4.2's routing requirement ("Qwen for implementation, optionally Gemma for classification") — those are two *specific* models the caller must address deterministically, not "whichever backend is first" or "walk the list until one validates." `_select_backend_by_name(cfg, name)` resolves one `[[llm.backends]]` entry by its own `name` field — additive, zero risk to the existing position-based selection the four diagnostic functions still use unchanged.

**Why `complete()` has its own small HTTP-calling function (`_worker_chat_completion`/`_worker_call_with_retry`) instead of reusing `_chat_completion`/`_call_with_retry` directly.** See the Decisions table below — in short: those two functions' return contract (a bare content string) is pinned by 2395 lines of existing tests across four already-shipped functions; retrofitting usage-capture and extra body fields into them for a need none of those four functions have would be the wrong kind of "reuse." What's genuinely shared and stable — config loading, backend resolution, the error hierarchy, the retry-loop *shape* — is reused as-is; only the final HTTP-call-and-parse step is a parallel, small function.

**Two real, empirically-discovered extensions this milestone required, confirmed live against the actual running oMLX server before being designed around (not assumed from its docs):**

1. **Output must be capped.** None of the four existing functions ever send `max_tokens` — unbounded output was fine for short structured proposals but is not acceptable for a worker call, where a model can run on indefinitely. `complete()` adds `max_tokens` as an explicit, optional body field.
2. **`Qwen3.8-27B-4bit` is a reasoning model, and reasoning tokens are not free.** A live test call with `max_tokens=10` returned `finish_reason="length"` having spent the entire budget on `reasoning_content` before ever producing an answer — the model never got to respond. oMLX honors a top-level `enable_thinking: false` request field (confirmed against the real, running server, not assumed from any spec) which suppresses this and dramatically reduces both latency and token cost. `complete()` exposes `enable_thinking` explicitly for this reason; M4.2's routing defaults it to `false` for the worker role (see `docs/llds/worker-adapter.md`) — a deliberate, evidence-based default, not a guess.

**`usage` is propagated, not recomputed.** oMLX's OpenAI-compatible response already reports `prompt_tokens`/`completion_tokens`/`time_to_first_token`/`prompt_tokens_per_second`/`generation_tokens_per_second` per call — exactly the per-call performance data M4.6's benchmarking needs. `CompletionUsage` (`src/modok/llm/models.py`) carries these through verbatim; a field a given backend doesn't report stays `None` rather than being estimated.

## LiteLLM Backend & Accounting Correlation (M4D)

LiteLLM (free, self-hosted) is reachable through the exact same backend abstraction as any other `protocol="openai"` entry — no new wire protocol, no gateway rewrite. What's new is a correlation channel and a fail-closed accounting check, both scoped to backends that opt in.

**Backend config gains one new field**: `accounting: str | None = None`. When set to `"litellm"`, two things follow:

1. **Config-load-time no-substitution guard.** `PolicyConfig`/gateway config loading raises `LLMConfigError` immediately if `mode="auto"` is combined with any backend entry carrying `accounting="litellm"` — an auto-escalating list must never be able to include a LiteLLM-accounted route. This is checked once, at load, not per-call, so a misconfiguration can't pass undetected through some calls and not others.
2. **A pre-call fail-closed budget check** (`_check_litellm_budget_available`), run before the worker HTTP call: queries LiteLLM's own key/team spend-check endpoint (not `/health` — see rationale in ADR-0012) for real accounting data. If that can't be positively confirmed, the gateway raises `LLMBudgetUnavailableError(LLMGatewayError)` and makes no call. Independently, MODOK's own conservative admission ceiling (a small local config value, not delegated to LiteLLM) must also permit the call when the resolved backend is cloud-capable; this is checked even when LiteLLM's own budget check passes. Implements CTRL-PROP-018 (`docs/controller-property-register.md`).

**`complete()` gains an optional `correlation` parameter:**

```python
@dataclass(frozen=True)
class CorrelationIds:
    project_slug: str
    ticket_id: str              # the GitHub issue; no separate issue/task split exists yet
    run_id: str
    retry_count: int            # the attempt number, from the run ledger
    request_id: str             # uuid4, minted once per complete() call

async def complete(
    messages: list[dict],
    *,
    backend_name: str,
    correlation: CorrelationIds | None = None,
    max_tokens: int | None = None,
    enable_thinking: bool | None = None,
    temperature: float | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> WorkerCompletionResult
```

`correlation`, when provided, is forwarded as the request body's `metadata` field — **only** for backends with `accounting="litellm"`; a non-LiteLLM backend (direct oMLX) never receives it, since there is no accounting store on the other end to correlate against. This keeps ADR-0007's pointer-first rule intact: the five identifiers are pointers into the controller's own run ledger, not content, and they're the only thing that crosses into LiteLLM's Postgres store.

**Message-content logging is off by default** for any `accounting="litellm"` backend — the rendered LiteLLM config always carries `turn_off_message_logging: true`; `install.sh`/`health.sh` (`docs/llds/modok-platform-deployment.md`) additionally verify this against the actual Postgres data after a real call, not only the config intent.

**Why a fifth error type instead of reusing `LLMUnavailableError`.** `LLMUnavailableError` means "all backends exhausted after retries" — a transport/availability claim. `LLMBudgetUnavailableError` is a distinct claim ("budget/accounting state could not be confirmed") that must never be retried into a different backend or silently treated as "try again" — conflating the two would let a budget-enforcement gap masquerade as an ordinary retryable failure.

## Backend Model

The gateway supports two wire protocols:

- **`ollama`** — Ollama's native `/api/chat` endpoint. Sends Ollama-specific fields (`think`, `format`, `keep_alive`, `options.num_ctx`). Use for a locally-running Ollama instance.
- **`openai`** — OpenAI-compatible `/chat/completions` endpoint with `response_format: {type: "json_object"}`. Use for oMLX, LM Studio, vllm, actual OpenAI/Anthropic, or any other OpenAI-compatible server — local or remote.

The protocol is independent of where the server lives. An oMLX server on localhost uses `protocol = "openai"`; an Ollama server on a remote host uses `protocol = "ollama"`.

### Backend list and dispatch mode

Backends are configured as an ordered list. The gateway walks the list according to `mode`:

- **`auto`** (default) — tries backends in order. If a backend returns a response that passes validation, returns immediately. If validation fails (`LLMResponseError`), escalates to the next backend. Escalation to any given backend happens at most once per call.
- **`first`** — uses only the first backend in the list; never escalates regardless of the result.

The `backend` parameter on each public function is a legacy shim: `"local"` maps to `first` mode using backends[0]; `"remote"` maps to `first` mode using backends[-1]; `"auto"` maps to `auto` mode over the full list.

### Configuration (from `~/.modok/config.toml`)

```toml
# Backends tried in order. protocol: "ollama" or "openai".
[[llm.backends]]
name     = "local-mlx"
protocol = "openai"
endpoint = "http://localhost:10240"
model    = "your-model-name"
api_key  = ""                      # optional; read from MODOK_LLM_API_KEY env var if absent

[[llm.backends]]
name     = "cloud-fallback"
protocol = "openai"
endpoint = "https://api.anthropic.com/v1"
model    = "claude-haiku-4-5-20251001"
api_key  = ""                      # or set MODOK_LLM_API_KEY

[llm]
mode     = "auto"                  # "auto" | "first"
timeout_seconds = 30               # default; overridden per call type below
timeout_parse_ticket    = 30       # background-safe; can be slow
timeout_propose_metadata = 15      # interactive (--fix workflow); must feel fast
timeout_propose_similarity = 15    # interactive; surfaced to user
timeout_summarise_packet   = 30    # background; called after retrieval
max_retries     = 2
cegis_fix_enabled = true
cegis_max_iterations_propose_metadata = 1   # one repair attempt; total max 2 LLM calls
counterexample_fixture_dir = ""             # required when using --emit-counterexamples; points to modok's own tests/fixtures/llm_gateway/
```

**Legacy flat keys** (`local_endpoint`, `local_model`, `remote_endpoint`, `remote_model`, `remote_api_key`) are still accepted and synthesized into a two-entry backends list at runtime. New configs should use `[[llm.backends]]` instead.

Per-call-type timeouts take precedence over `timeout_seconds`. If a per-call-type key is absent, `timeout_seconds` is used.

API key is read from the backend entry's `api_key` field first, then from the environment variable `MODOK_LLM_API_KEY`. If neither is set and a backend with `protocol = "openai"` is called, the gateway raises `LLMConfigError`. Ollama backends do not require an API key.

## Retry and Timeout

- Each attempt uses the per-call-type timeout (15s for interactive calls, 30s for background; see Configuration).
- On timeout or 5xx response: retry up to `max_retries` times with 1s fixed delay (no exponential — LLM calls are already slow; backoff adds negligible benefit).
- On 4xx (auth, rate limit): raise `LLMGatewayError` immediately without retry — these are caller/config errors, not transient failures.
- After all retries exhausted: raise `LLMUnavailableError`.
- `LLMResponseError` is always a hard exception; the caller decides whether to degrade gracefully. For `propose_metadata` the CLI catches and warns; for `parse_ticket` the caller falls back to an empty parse result. The gateway does not swallow errors.

## Structured Output

All three call types use `response_format: {"type": "json_object"}` to constrain output. The gateway validates the response against a pydantic model before returning. If the model ignores the format hint (common with smaller local models), the validator attempts to extract JSON from the raw text before raising. If validation fails after all retries, raises `LLMResponseError`.

### Prompt discipline

Each call type has a fixed system prompt template stored in `modok/llm/prompts.py`. Templates are frozen strings — no runtime prompt construction beyond interpolating the specific values (raw text, missing field names, etc.). This keeps the gateway testable and auditable.

## Response Types

### `TicketParseResult`

```python
@dataclass
class TicketParseResult:
    feature_slugs: list[str]   # validated against valid_slugs if provided; legacy "feature_slug" field accepted
    error_signatures: list[str]
    environment: dict[str, str]
    symptoms: list[str]
    confidence: float          # 0.0–1.0; model self-reported; 0.0 if absent
    raw_response: str          # in-memory only; caller logs if desired; not persisted by gateway
    mentioned_files: list[str] # file paths explicitly named in ticket text; empty list if none
```

`parse_ticket` accepts optional context parameters forwarded from the DRE: `valid_slugs`, `feature_slugs`, `module_slugs`, `feature_descriptions`, `module_descriptions`, `module_elements`, `module_source_files`. These are interpolated into the prompt to guide the LLM toward valid slugs and reduce hallucination. The gateway validates that returned `feature_slugs` are in `valid_slugs` when provided.

### `summarise_packet` return

Returns a plain `str` — a single diagnostic sentence. The system prompt instructs the LLM to prioritize signals in this order: matched elements (named explicitly) > named errors or known issues > relevant files > recent commits. The response is a JSON object `{"summary": "..."}` parsed and validated before the string is returned.

### `MetadataProposal`

```python
@dataclass
class MetadataProposal:
    proposed_fields: dict[str, Any]   # field_name → proposed_value
    confidence: float
    evidence: str                     # one-sentence rationale
    raw_response: str
```

### `SimilarityProposal`

```python
@dataclass
class SimilarityProposal:
    known_issue_id: str
    score: float
    method: str          # always "llm" from this gateway
    evidence_anchors: list[str]
    raw_response: str
```

## Error Types

```python
class LLMGatewayError(Exception): pass
class LLMConfigError(LLMGatewayError): pass             # missing/invalid config
class LLMUnavailableError(LLMGatewayError): pass        # all retries exhausted
class LLMResponseError(LLMGatewayError): pass           # response failed validation
class LLMBudgetUnavailableError(LLMGatewayError): pass  # M4D: accounting/budget state could not be confirmed; fail closed
```

## Metadata Proposal Verifier

The verifier is a pure function in `modok/ingestion/verifier.py`. It is called by the ingestion pipeline after receiving a `MetadataProposal` from the gateway. The gateway itself does not verify — it has no registry access.

```python
@dataclass
class VerificationResult:
    valid_fields: dict[str, Any]      # fields that passed all checks
    rejected_fields: list[RejectedField]  # fields that failed, with reasons
    is_valid: bool                    # True if rejected_fields is empty

@dataclass
class RejectedField:
    field: str
    bad_value: Any
    reason: str
    repair_instruction: str           # included in CEGIS repair prompt

def verify_proposal(
    proposal: MetadataProposal,
    missing_fields: list[str],
    existing_frontmatter: dict,
    registry: Registry,
) -> VerificationResult
```

### Hard checks (all fields)

- `proposed_fields` must be a dict.
- `confidence` must be a float in [0.0, 1.0].
- `evidence` must be a non-empty string.
- Every key in `proposed_fields` must appear in `missing_fields` — extra fields are rejected individually, not as a whole-proposal failure.
- No key in `proposed_fields` may already exist in `existing_frontmatter` — overwrite attempts are rejected.
- Every proposed value must have the correct type for its field.
- Enum fields must use known enum values.
- Slug fields (`feature_slug`, `module_slug`, error signature slugs) must exist in the registry.
- List fields must be deduplicated.
- Empty values are rejected unless the field explicitly allows them.

### Evidence checks (proposal-level)

The `evidence` field is a single string on the whole `MetadataProposal`, not per-field. If evidence fails, all proposed fields are rejected.

Two-tier check:
- **Hard**: fewer than 15 characters — objectively too short to be useful (catches "N/A", "See above.", blank).
- **Soft pattern**: matches a hardcoded filler list (strings starting with "The document is about", "This document describes", "Based on the document", "The file mentions"). Not configurable — new patterns become code changes with fixtures.

A short but specific string (e.g. `"shtp.c line 42"` at 14 chars) fails the hard check. This is intentional: if the evidence is that specific, it should be written out as a sentence.

### Safety checks (structural)

These are enforced by the pipeline, not the verifier function, but documented here for completeness:
- The gateway must not write to the doc file.
- The gateway must not write to Quine.
- Invalid proposals must not be partially applied without the caller's explicit field-level decision.
- `raw_response` must not be persisted by the gateway.

### Verification result handling

**Default mode (`--fix` without `--strict`)**: accept `valid_fields`, skip `rejected_fields`. Each rejected field becomes a structured warning in the ingestion report. The doc is updated with passing fields only; remaining missing fields re-surface on the next ingest run.

**Strict mode (`--fix --strict`)**: if `rejected_fields` is non-empty, write nothing. Emit a structured error per rejected field.

## Bounded CEGIS Repair Loop

When the verifier rejects one or more fields, the ingestion pipeline may attempt one repair. The gateway is not aware of the repair loop — it receives a second `propose_metadata` call with an augmented prompt that includes the counterexamples.

```
propose_metadata(doc, frontmatter, missing_fields)
  │
  ▼
verify_proposal(...)
  │
  ├── all valid → accept valid_fields
  │
  └── some rejected
         │
         ▼
     build counterexamples from rejected_fields
         │
         ▼
     propose_metadata(doc, frontmatter, remaining_missing_fields,
                      repair_context=counterexamples)   ← second call
         │
         ▼
     verify_proposal(...)
         │
         ├── valid fields → accept (accumulated with initial valid_fields)
         └── still rejected → warn, skip those fields
```

Config:
```toml
[llm]
cegis_fix_enabled = true
cegis_max_iterations_propose_metadata = 1   # one repair attempt; total max 2 LLM calls per field set
```

The repair loop runs only when `cegis_fix_enabled = true`. In non-interactive mode (CLI-INGEST-004), both the initial proposal and the repair attempt are suppressed — no LLM calls are made.

### Counterexample format (repair prompt input)

```yaml
counterexamples:
  - field: proposed_fields.feature_slug
    reason: "Proposed slug is not in the known feature registry."
    bad_value: "docs"
    allowed_values: [ingestion, retrieval, llm-gateway, quine-client]
    repair_instruction: "Choose an allowed feature_slug only if supported by the document body. Otherwise omit the field."

  - field: proposed_fields.owner
    reason: "Field was not requested in missing_fields."
    bad_value: "platform"
    repair_instruction: "Only propose fields listed in missing_fields."
```

### Counterexample file emission (`--emit-counterexamples`)

When `--emit-counterexamples` is passed to `modok ingest --fix`, rejected fields from both the initial proposal and the repair attempt are written as a YAML counterexample file to the path configured in `llm.counterexample_fixture_dir` (pointing to modok's own `tests/fixtures/llm_gateway/`, not the project repo). This feeds the offline CEGIS eval corpus directly. The file is named `{doc_slug}_{iso_timestamp}.yaml` and follows the format above extended with `input`, `expected`, and `actual` sections (see `docs/Offline-cegis-brainstorm.md`). When `counterexample_fixture_dir` is not configured, the command exits `1` with a clear error before making any LLM calls.

## ID Scheme

The LLM Gateway writes no nodes — it has no Quine ID concerns. Callers own node creation.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Worker-completion HTTP path (M4.1) | New `_worker_chat_completion`/`_worker_call_with_retry`, parallel to `_chat_completion`/`_call_with_retry` | Extend `_chat_completion`'s return type to `(content, usage)` and thread it through the existing four functions | `_chat_completion` has exactly one caller (`_call_with_retry`), which has exactly one caller (`_dispatch_async`), which has exactly four callers — all with existing tests built around today's bare-string return. Changing that contract to add a feature none of the four need risks all of them for zero benefit; a parallel function sharing config/backend-resolution/error-types is the right-sized reuse. |
| Backend addressing for worker calls | By configured `name=` field (`_select_backend_by_name`) | Reuse `backend="local"/"remote"/"auto"` | Those select by *list position* or walk-with-escalation — meaningless for "always use this specific model," which is what M4.2's deterministic routing needs |
| `max_tokens` | Explicit optional param on `complete()` only | Add to `_chat_completion` for all four existing functions too | None of the four diagnostic functions have ever needed an output cap in practice (their outputs are short structured proposals); adding it everywhere is unjustified scope for M4.1 |
| `enable_thinking` | Explicit optional param, defaulted per-role by the caller (M4.2), not hardcoded in the gateway | Always disable thinking for every worker call; let the model's own default decide | The gateway is a thin mechanism, not a policy-maker — discovered empirically that `Qwen3.8-27B-4bit` needs this set to produce output within any practical `max_tokens` budget (reasoning tokens otherwise consume the whole budget), but whether thinking ever helps patch quality is an open question worth measuring (M4.6), not foreclosing here |
| Two wire protocols | `ollama` (native `/api/chat`) and `openai` (`/chat/completions`) | Single OpenAI-compatible path for all backends | Ollama's native API supports `think`, `format`, `keep_alive`, `num_ctx`; forcing OpenAI compat on Ollama loses those knobs. Keeping both lets each server speak its own dialect. |
| Protocol is independent of host location | `protocol = "openai"` works for localhost oMLX or remote Claude | `local` = Ollama, `remote` = OpenAI | "Local vs remote" is a network topology fact, not a wire-format fact. An oMLX server is local but speaks OpenAI; naming the protocol directly removes the ambiguity. |
| Ordered backends list | `[[llm.backends]]` TOML array | Single primary + single fallback flat keys | A list is the natural generalisation: one, two, or ten backends all fit the same config shape. The old two-slot model was a one-way door. |
| `auto` mode walks list; escalates only on validation failure | Walk in order; stop on first valid response | Escalate on low confidence; always try all | Confidence scores from small models are unreliable; validation failure is a concrete, deterministic signal. Stopping on success avoids unnecessary cloud calls. |
| Legacy flat keys preserved as compat shim | `_resolve_backends()` synthesizes from flat keys when `backends` list is absent | Hard break; require migration | Existing configs keep working without change. The shim is a one-way read — it never writes flat keys back. |
| Fixed 1s retry delay | Simple fixed delay | Exponential backoff | LLM calls are already 5–30s; backoff adds negligible benefit and complicates reasoning |
| API key per backend entry | `api_key` in each `[[llm.backends]]` entry; env var fallback | Single global `remote_api_key` | Each backend has its own credentials. A global key only makes sense when there is exactly one remote — which is now just a special case of one entry. |
| `response_format: json_object` | JSON mode on openai-protocol calls | Free-form text parsed with regex; function calling / tool use | JSON mode is the most portable structured output across all OpenAI-compatible providers; function calling is provider-specific |
| Prompts in `prompts.py` | Fixed frozen templates | Loaded from YAML/TOML at runtime; user-configurable | Fixed templates are auditable and testable; runtime loading adds attack surface and complexity |
| Gateway never writes | Proposals returned to caller | Gateway writes directly to Quine; gateway writes to doc file | Keeps write path mechanical; gateway is purely read/inference; audit trail stays in caller |
| `propose_similarity` caller supplies candidates | Caller pre-fetches `KnownIssueSummary` list and passes to gateway | Gateway queries Quine directly | Gateway stays stateless; retrieval logic belongs in the retrieval engine |
| `LLMResponseError` is hard exception | Always raise; caller handles degradation | Gateway returns empty/partial result | Caller knows its UX context; swallowing errors in the gateway hides failures |
| `raw_response` persistence | In-memory only; returned in result struct | Gateway persists to audit log | Persistence is a future audit-log concern; current callers only need it for debug logging |
| Per-call-type timeouts | 15s interactive (`propose_metadata`, `propose_similarity`), 30s background (`parse_ticket`, `summarise_packet`) | Single global timeout | Interactive paths must feel fast; background calls can be slower |
| `matched_elements` in `summarise_packet` | Passed explicitly by DRE; named in prompt priority list | Derive from files only | Without element names the LLM focuses on the file path; naming the element produces a more actionable summary |
| `summarise_packet` returns plain string | `str` return | `SummaryResult` dataclass | No additional metadata from the summary call is needed by callers; a plain string avoids a wrapper type |
| `repair_context` in `propose_metadata` | Optional parameter; gateway includes counterexamples in repair prompt when present | Separate `repair_metadata` function; always include repair context | Single function keeps the interface simple; `None` repair_context = initial call, non-None = repair call; no behavioral difference from gateway's perspective beyond prompt construction |
| CEGIS repair iteration cap | 1 (total 2 LLM calls max per field set) | Unlimited; 2 or 3 iterations | One repair is sufficient to distinguish "model can self-correct" from "prompt needs improvement"; more iterations delay interactive `--fix` UX with diminishing returns |
| Verifier location | `modok/ingestion/verifier.py`; not in gateway | `modok/llm/verifier.py` | Registry access required for slug/enum validation; gateway is stateless and registry-unaware |
| LiteLLM reached via `accounting="litellm"` backend flag (M4D) | New optional field on a backend entry; drives config-load no-substitution guard + pre-call budget check | A separate top-level `[litellm]` config block | Keeps LiteLLM a special case of the existing backend abstraction, not a parallel configuration system |
| Correlation forwarded only to `accounting="litellm"` backends (M4D) | `correlation` param on `complete()`, conditionally included in the request body | Always include correlation metadata regardless of backend | Direct oMLX has no accounting store to correlate against; sending it there would be a silent no-op at best, a leak of internal IDs to an unrelated server at worst |
| Budget check queries LiteLLM's spend endpoint, not `/health` (M4D) | A positive accounting-data check | Trust `/health` as a proxy for "budget enforcement works" | `/health` proves the process answers HTTP, not that Postgres-backed spend tracking is live — conflating the two was identified as a real gap in ADR-0012's review |
| `LLMBudgetUnavailableError` is its own type, not `LLMUnavailableError` (M4D) | Distinct exception | Reuse `LLMUnavailableError` | A budget-enforcement gap must never be treated as an ordinary retryable transport failure |

## Open Questions & Future Decisions

### Resolved
1. ✅ Backend protocol — two protocols: `ollama` (native `/api/chat`) and `openai` (OpenAI-compatible `/chat/completions`). Protocol is independent of host location.
2. ✅ Backend selection — ordered `[[llm.backends]]` list; `auto` mode walks list escalating on validation failure; `first` mode uses only backends[0].
3. ✅ API key source — per-backend `api_key` field first, `MODOK_LLM_API_KEY` env var fallback, `LLMConfigError` if an openai-protocol backend is called without a key.
4. ✅ Retry strategy — fixed 1s delay, `max_retries` attempts, immediate raise on 4xx.
5. ✅ Structured output — `json_object` response format on openai-protocol calls; `format: json` on ollama-protocol calls. Pydantic validation with raw-text JSON extraction fallback; `LLMResponseError` on failure.
6. ✅ Write responsibility — gateway returns proposals; callers own all writes.
7. ✅ `auto` escalation trigger — validation failure only; confidence score not used.
8. ✅ `propose_similarity` inputs — caller passes pre-fetched `KnownIssueSummary` list; gateway is stateless.
9. ✅ `LLMResponseError` handling — hard exception always; caller decides degradation strategy.
10. ✅ `raw_response` storage — in-memory only; no gateway persistence.
11. ✅ Per-call-type timeouts — 15s for interactive paths, 30s for background `parse_ticket`.
12. ✅ Per-call-type model selection — the backends list naturally supports different models per position; callers can supply a custom list if needed.
13. ✅ Legacy flat-key compat — `local_endpoint`/`local_model`/`remote_endpoint`/`remote_model`/`remote_api_key` synthesized into a two-entry backends list at load time; no migration required.
14. ✅ Worker-adapter completion (M4.1) — `complete()`, backend addressing by `name=`, `max_tokens`/`enable_thinking` as explicit params, usage propagated verbatim from the backend's own reported fields. See § Worker-Adapter Completion above.

### Deferred
1. **Streaming responses** — currently uses non-streaming completions. Streaming would improve perceived latency for long similarity proposals but adds response assembly complexity. Deferred until a concrete UX need arises.
2. **Prompt versioning** — prompts in `prompts.py` are frozen strings. If prompt tuning becomes a workflow, a versioning scheme (hash in log, stored alongside response) would help audit which prompt produced which result. Not needed at current scale.

## References

- `docs/llds/ingestion-pipeline.md` — primary caller for metadata proposal
- `docs/llds/quine-client.md` — write primitives (gateway does not use directly)
- `docs/high-level-design.md §2` — LLM-agnostic gateway decision
