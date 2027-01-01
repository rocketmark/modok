from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TicketParseResult:
    feature_slugs: list[str]
    error_signatures: list[str]
    environment: dict[str, str]
    symptoms: list[str]
    confidence: float
    raw_response: str
    mentioned_files: list[str] = field(default_factory=list)


@dataclass
class MetadataProposal:
    proposed_fields: dict[str, Any]
    confidence: float
    evidence: str
    raw_response: str


@dataclass
class SimilarityProposal:
    known_issue_id: str
    score: float
    method: str
    evidence_anchors: list[str]
    raw_response: str


@dataclass
class KnownIssueSummary:
    known_issue_id: str
    summary: str
    error_signatures: list[str] = field(default_factory=list)


@dataclass
class CompletionUsage:
    """Verbatim-as-available usage/perf fields from the backend's response
    (M4.1/M4.6) -- oMLX's OpenAI-compatible endpoint reports these directly;
    fields a given backend doesn't report stay None rather than being
    guessed or computed."""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None
    time_to_first_token: float | None = None
    total_time: float | None = None
    prompt_tokens_per_second: float | None = None
    generation_tokens_per_second: float | None = None


@dataclass(frozen=True)
class CorrelationIds:
    """M4D (reused as-is by M4D-R's Bifrost backend): pointers only
    (ADR-0007's pointer-first rule extended to the accounting plane) --
    forwarded as three request headers (docs/llds/llm-gateway.md "Bifrost
    Backend & Accounting Correlation") so a spend row can be traced back
    to the controller's own run ledger. ticket_id is the GitHub issue;
    this codebase has no separate issue/task split yet. request_id is
    minted fresh per complete() call, the finest-grained handle
    available."""

    project_slug: str
    ticket_id: str
    run_id: str
    retry_count: int
    request_id: str


@dataclass
class WorkerCompletionResult:
    """Result of a worker-adapter completion call (M4.1) -- distinct from
    the diagnostic-plane proposal types above: this is a raw completion
    plus enough provenance/perf data for a caller (the controller, via
    `modok llm-complete --json`) to validate and benchmark it. Unlike
    MetadataProposal etc., this function does no schema validation itself
    -- that's the controller's job per ADR-0001's plane separation; a
    "patch proposal" is an execution-plane concept the diagnostic-plane
    gateway has no business knowing the shape of."""
    content: str
    backend_name: str
    model: str
    finish_reason: str | None
    usage: CompletionUsage
    reasoning_content: str | None = None
