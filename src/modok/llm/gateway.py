from __future__ import annotations
import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx

from modok.llm.errors import (
    LLMBudgetUnavailableError,
    LLMConfigError,
    LLMGatewayError,
    LLMResponseError,
    LLMUnavailableError,
)
from modok.llm.models import (
    CompletionUsage,
    CorrelationIds,
    KnownIssueSummary,
    MetadataProposal,
    SimilarityProposal,
    TicketParseResult,
    WorkerCompletionResult,
)
from modok.llm import prompts
from modok.quine.models import CustomerIssue


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def _load_config() -> dict:
    import tomllib

    config_path = Path.home() / ".modok" / "config.toml"
    if not config_path.exists():
        return {}
    with open(config_path, "rb") as f:
        data = tomllib.load(f)
    return data.get("llm", {})


def _get_timeout(cfg: dict, key: str) -> float:
    return float(cfg.get(key) or cfg.get("timeout_seconds", 30))


def _resolve_api_key(cfg: dict, key_field: str = "remote_api_key") -> str:
    key = cfg.get(key_field, "")
    if not key:
        key = os.environ.get("MODOK_LLM_API_KEY", "")
    return key


# ---------------------------------------------------------------------------
# Backend list resolution
# ---------------------------------------------------------------------------


def _resolve_backends(cfg: dict) -> list[dict]:
    """Return an ordered list of backend dicts with keys: endpoint, model, api_key, native_ollama,
    accounting, cloud_capable.

    Supports both new-style [[llm.backends]] list and legacy flat local_*/remote_* keys.

    M4D-R (LLM-BIFROST-001): raises LLMConfigError, at load time, when `mode="auto"` (the
    default) is combined with more than one backend where at least one carries
    `accounting="bifrost"` -- an auto-escalating list must never be able to include a
    Bifrost-accounted route next to anything else. A single-entry list is never
    ambiguous (nothing to escalate to), matching LLM-BACK-005's existing precedent.

    M4D-R (LLM-BIFROST-002): raises LLMConfigError, at load time and regardless of
    `mode`, when any backend carries the superseded M4D value `accounting="litellm"` --
    M4D-R does not support both gateway backends simultaneously; this is a migration
    error, not a silent fallback.
    """
    backends_raw: list[dict] = cfg.get("backends", [])
    if backends_raw:
        result = []
        for b in backends_raw:
            protocol = b.get("protocol", "ollama")
            api_key = b.get("api_key", "") or _resolve_api_key(b, "api_key")
            result.append({
                "name": b.get("name", ""),
                "role": b.get("role", ""),
                "endpoint": b.get("endpoint", "http://localhost:11434"),
                "model": b.get("model", "llama3.2"),
                "api_key": api_key,
                "native_ollama": (protocol == "ollama"),
                "accounting": b.get("accounting"),
                "cloud_capable": bool(b.get("cloud_capable", False)),
            })

        if any(b["accounting"] == "litellm" for b in result):
            raise LLMConfigError(
                "accounting=\"litellm\" is no longer supported -- M4D-R replaced the "
                "LiteLLM/Postgres/Docker gateway with Bifrost. Migrate the backend "
                "entry to accounting=\"bifrost\" and point it at a running Bifrost "
                "instance. See docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md."
            )

        mode = cfg.get("mode", "auto")
        if mode == "auto" and len(result) > 1 and any(
            b["accounting"] == "bifrost" for b in result
        ):
            raise LLMConfigError(
                "mode=\"auto\" may not be combined with more than one backend when any "
                "backend has accounting=\"bifrost\" -- a Bifrost-accounted route must be "
                "the sole entry in its list (mode=\"first\"), never part of an "
                "auto-escalating list. See docs/adr/0014."
            )
        return result

    # Legacy flat keys → synthesize list
    result = [{
        "name": "",
        "role": "",
        "endpoint": cfg.get("local_endpoint", "http://localhost:11434"),
        "model": cfg.get("local_model", "llama3.2"),
        "api_key": "",
        "native_ollama": True,
        "accounting": None,
        "cloud_capable": False,
    }]
    remote_ep = cfg.get("remote_endpoint", "")
    remote_mod = cfg.get("remote_model", "")
    if remote_ep and remote_mod:
        api_key = _resolve_api_key(cfg)
        if not api_key:
            raise LLMConfigError(
                "No API key found — set remote_api_key in config or MODOK_LLM_API_KEY env var"
            )
        result.append({
            "name": "",
            "role": "",
            "endpoint": remote_ep,
            "model": remote_mod,
            "api_key": api_key,
            "native_ollama": False,
            "accounting": None,
            "cloud_capable": False,
        })
    return result


def _select_backend_by_name(cfg: dict, name: str) -> dict:
    """M4.1: resolve one configured [[llm.backends]] entry by its `name` field
    -- the mechanism deterministic worker routing (M4.2) uses to address a
    specific model (e.g. the Qwen worker backend) rather than walking the
    local/remote/auto backend-list logic _dispatch_async uses for diagnostic
    calls. Raises LLMConfigError if no backend with this name is configured."""
    for b in _resolve_backends(cfg):
        if b["name"] == name:
            return b
    raise LLMConfigError(f"No [[llm.backends]] entry configured with name={name!r}")


def _check_remote_config(cfg: dict) -> tuple[str, str, str]:
    """Return (endpoint, model, api_key) or raise LLMConfigError. Legacy helper."""
    endpoint = cfg.get("remote_endpoint", "")
    model = cfg.get("remote_model", "")
    if not endpoint or not model:
        raise LLMConfigError(
            "remote_endpoint and remote_model must be configured for remote backend"
        )
    api_key = _resolve_api_key(cfg)
    if not api_key:
        raise LLMConfigError(
            "No API key found — set remote_api_key in config or MODOK_LLM_API_KEY env var"
        )
    return endpoint, model, api_key


# ---------------------------------------------------------------------------
# JSON extraction fallback
# ---------------------------------------------------------------------------


def _extract_json(raw: str) -> dict | None:
    """Attempt to extract a JSON object from raw text using bracket counting.

    Tries each '{' in the string as a candidate start, advancing past failures.
    """
    search_from = 0
    while True:
        start = raw.find("{", search_from)
        if start == -1:
            return None
        depth = 0
        in_string = False
        escape = False
        end = None
        for i, ch in enumerate(raw[start:], start):
            if escape:
                escape = False
                continue
            if ch == "\\" and in_string:
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end is None:
            search_from = start + 1
            continue
        try:
            return json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            search_from = start + 1


# ---------------------------------------------------------------------------
# Core HTTP calls
# ---------------------------------------------------------------------------


def _check_response_status(resp: httpx.Response) -> None:
    if resp.status_code >= 500:
        raise LLMUnavailableError(f"Server error {resp.status_code}")
    if resp.status_code >= 400:
        raise LLMGatewayError(f"Client error {resp.status_code}: {resp.text}")


async def _ollama_chat_completion(
    messages: list[dict],
    endpoint: str,
    model: str,
    timeout: float,
    temperature: float | None = None,
    num_ctx: int | None = None,
) -> str:
    """Native Ollama API — disables thinking, requests JSON output."""
    options: dict = {}
    if temperature is not None:
        options["temperature"] = temperature
    if num_ctx is not None:
        options["num_ctx"] = num_ctx
    body: dict = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "format": "json",
        "keep_alive": -1,
    }
    if options:
        body["options"] = options
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            resp = await client.post(
                f"{endpoint.rstrip('/')}/api/chat",
                headers={"Content-Type": "application/json"},
                json=body,
            )
        except httpx.TimeoutException as exc:
            raise asyncio.TimeoutError(str(exc)) from exc

    _check_response_status(resp)
    data = resp.json()
    return data["message"]["content"]


async def _chat_completion(
    messages: list[dict],
    response_format: dict,
    endpoint: str,
    model: str,
    timeout: float,
    api_key: str = "",
    temperature: float | None = None,
) -> str:
    """OpenAI-compatible API — used for remote backends."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body: dict = {
        "model": model,
        "messages": messages,
        "response_format": response_format,
        "stream": False,
    }
    if temperature is not None:
        body["temperature"] = temperature

    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            # Stream the response to tolerate servers that send a complete JSON body
            # but close the connection without the final chunked-encoding terminator
            # (observed in oMLX >=0.4 for large prompts).
            async with client.stream(
                "POST",
                f"{endpoint.rstrip('/')}/chat/completions",
                headers=headers,
                json=body,
            ) as resp:
                chunks: list[bytes] = []
                try:
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                except httpx.RemoteProtocolError:
                    pass  # incomplete chunked terminator — body is already complete
                raw = b"".join(chunks)
        except httpx.TimeoutException as exc:
            raise asyncio.TimeoutError(str(exc)) from exc

    # Build a minimal response-like object for status checking
    class _Resp:
        def __init__(self, status_code: int, content: bytes) -> None:
            self.status_code = status_code
            self.text = content.decode("utf-8", errors="replace")
        def json(self) -> dict:
            return json.loads(self.text)

    resp_obj = _Resp(resp.status_code, raw)
    _check_response_status(resp_obj)  # type: ignore[arg-type]
    data = resp_obj.json()
    return data["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# Retry + backend selection
# ---------------------------------------------------------------------------


async def _call_with_retry(
    messages: list[dict],
    response_format: dict,
    endpoint: str,
    model: str,
    timeout: float,
    api_key: str,
    max_retries: int,
    native_ollama: bool = False,
    temperature: float | None = None,
    num_ctx: int | None = None,
) -> str:
    last_exc: Exception = LLMUnavailableError("no attempts made")
    for attempt in range(max_retries + 1):
        try:
            if native_ollama:
                return await _ollama_chat_completion(
                    messages=messages,
                    endpoint=endpoint,
                    model=model,
                    timeout=timeout,
                    temperature=temperature,
                    num_ctx=num_ctx,
                )
            return await _chat_completion(
                messages=messages,
                response_format=response_format,
                endpoint=endpoint,
                model=model,
                timeout=timeout,
                api_key=api_key,
                temperature=temperature,
            )
        except (asyncio.TimeoutError, LLMUnavailableError) as exc:
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(1)
        except LLMGatewayError:
            raise  # 4xx — no retry
    raise LLMUnavailableError(f"All {max_retries + 1} attempts failed") from last_exc


def _parse_and_validate(raw: str, validator) -> Any:
    """Parse raw string as JSON, try extraction fallback, run validator. Raises LLMResponseError."""
    data = None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = _extract_json(raw)

    if data is None:
        raise LLMResponseError(f"No JSON found in response: {raw[:200]!r}")

    try:
        return validator(data, raw)
    except (KeyError, TypeError, ValueError) as exc:
        raise LLMResponseError(f"Response failed schema validation: {exc}") from exc


async def _dispatch_async(
    messages: list[dict],
    response_format: dict,
    timeout: float,
    cfg: dict,
    backend: str,
    validator,
    max_retries: int,
) -> Any:
    """Resolve backends, call with retry, parse and validate. Used by all async public functions.

    backend parameter: "auto" walks all backends escalating on validation failure;
    "local"/"first" uses only the first backend; "remote" uses only the last backend
    (legacy compat). New configs should use mode= in the toml instead.
    """
    all_backends = _resolve_backends(cfg)

    # Legacy backend= values map to a slice of the list
    if backend == "remote":
        # Legacy: use only the last (remote) backend; raise config error if only one
        if len(all_backends) < 2:
            _check_remote_config(cfg)  # raises LLMConfigError
        selected = all_backends[-1:]
        mode = "first"
    elif backend in ("local", "first"):
        selected = all_backends[:1]
        mode = "first"
    else:
        # "auto" or anything else: walk full list
        selected = all_backends
        mode = "auto"

    last_exc: Exception = LLMResponseError("no backends")
    for i, b in enumerate(selected):
        raw = await _call_with_retry(
            messages=messages,
            response_format=response_format,
            endpoint=b["endpoint"],
            model=b["model"],
            timeout=timeout,
            api_key=b["api_key"],
            max_retries=max_retries,
            native_ollama=b["native_ollama"],
        )
        if mode == "first" or i == len(selected) - 1:
            return _parse_and_validate(raw, validator)
        # auto mode: try to validate; escalate to next on failure
        try:
            return _parse_and_validate(raw, validator)
        except LLMResponseError as exc:
            last_exc = exc

    raise last_exc


# ---------------------------------------------------------------------------
# Worker-adapter completion (M4.1) -- a separate, additive call path.
#
# _chat_completion/_call_with_retry/_dispatch_async above are reused as-is
# (zero changes) by parse_ticket/propose_metadata/propose_similarity/
# summarise_packet, and 2395 lines of existing tests pin their exact return
# contract (a bare content string). Retrofitting usage-capture/extra body
# fields into that shared path would mean changing what those four
# functions' internals return, for a benefit none of them need. Instead,
# complete() gets its own small HTTP-calling function below, sharing what's
# actually stable and shared: config loading, backend resolution, the error
# hierarchy, and the same retry-loop shape -- see
# docs/llds/llm-gateway.md Decisions & Alternatives for the full rationale.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# M4D-R: Bifrost accounting -- fail-closed budget check and local admission
# ceiling. A passing /health response is deliberately NOT accepted as proof
# budget enforcement works (docs/adr/0014, same rationale M4D established
# for LiteLLM in docs/adr/0012); this queries Bifrost's own virtual-key
# quota endpoint for real accounting data instead.
# ---------------------------------------------------------------------------

# A small, local, MODOK-owned ceiling on cloud-capable calls -- corroborating
# evidence alongside Bifrost's own accounting, never delegated to it. Reset
# is a process-lifetime concern the controller owns; this module just
# enforces whatever count it's been told about.
_cloud_admission_calls_made = 0


def _check_local_admission_ceiling(cfg: dict) -> None:
    """Raises LLMBudgetUnavailableError when MODOK's own conservative
    admission ceiling for cloud-capable calls is exhausted, independent of
    whatever Bifrost itself reports. `cloud_admission_ceiling` is unset
    (None) by default, meaning "no cloud-capable backend is configured to
    need this check" -- callers only reach here for cloud_capable=True
    backends, and a missing ceiling for one of those is itself fail-closed
    (CTRL-PROP-018), not an unlimited allowance."""
    global _cloud_admission_calls_made
    ceiling = cfg.get("cloud_admission_ceiling")
    if ceiling is None:
        raise LLMBudgetUnavailableError(
            "cloud_admission_ceiling is not configured; refusing a cloud-capable "
            "call rather than assuming an unlimited allowance"
        )
    if _cloud_admission_calls_made >= int(ceiling):
        raise LLMBudgetUnavailableError(
            f"MODOK's own cloud_admission_ceiling ({ceiling}) is exhausted for this process"
        )
    _cloud_admission_calls_made += 1


def _bifrost_admin_base(endpoint: str) -> str:
    """Bifrost's governance API (/api/governance/...) lives at the server
    root, not under the OpenAI-compatible /v1 completions path backend
    entries configure as `endpoint` -- same host-vs-path-prefix pattern
    M4D found for LiteLLM's own admin API."""
    base = endpoint.rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base


async def _check_bifrost_budget_available(endpoint: str, api_key: str, timeout: float) -> None:
    """Queries Bifrost's own virtual-key quota endpoint
    (GET /api/governance/virtual-keys/quota, authenticated with the
    backend's own virtual key via the x-bf-vk header) for real accounting
    data. A /health response alone is explicitly not accepted here -- it
    proves only that the gateway process answers HTTP, not that its
    SQLite-backed spend tracking is live (docs/adr/0014).

    An empty `budgets` array is treated identically to an unreachable or
    erroring endpoint (LLM-BIFROST-004): live preflight testing found that
    a virtual key with no budget attached returns the same empty array a
    broken check would, so "budget state could not be positively
    confirmed" is the only safe reading of an empty array -- never
    "unlimited, proceed"."""
    headers = {"x-bf-vk": api_key}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(
                f"{_bifrost_admin_base(endpoint)}/api/governance/virtual-keys/quota",
                headers=headers,
            )
    except (httpx.TimeoutException, httpx.RequestError) as exc:
        raise LLMBudgetUnavailableError(
            f"Bifrost budget/accounting check unreachable: {exc}"
        ) from exc

    if resp.status_code != 200:
        raise LLMBudgetUnavailableError(
            f"Bifrost budget/accounting check returned {resp.status_code}"
        )
    try:
        data = resp.json()
        budgets = data["budgets"]
        if not budgets:
            raise KeyError("budgets is empty")
        if not any(
            float(b.get("current_usage", 0)) < float(b.get("max_limit", 0))
            for b in budgets
        ):
            raise ValueError("every configured budget is exhausted")
    except (json.JSONDecodeError, KeyError, AttributeError, ValueError, TypeError) as exc:
        raise LLMBudgetUnavailableError(
            "Bifrost budget/accounting check returned no confirmable, available budget"
        ) from exc


async def _worker_chat_completion(
    messages: list[dict],
    endpoint: str,
    model: str,
    timeout: float,
    api_key: str = "",
    max_tokens: int | None = None,
    enable_thinking: bool | None = None,
    temperature: float | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, dict, str | None, str | None]:
    """Returns (content, usage_dict, finish_reason, reasoning_content).

    Unlike _chat_completion, always requests response_format={"type":
    "json_object"} is NOT assumed here -- the worker-adapter caller decides
    per CTRL-WORKER-* whether structured JSON is required; this function
    just passes through whatever response_format it's given (or none).

    `extra_headers` (M4D-R, LLM-BIFROST-007): correlation identifiers for
    accounting="bifrost" backends are forwarded as request headers, not a
    request-body field -- unlike M4D's LiteLLM backend, which used a
    `metadata` body field. `complete()` never sends a `fallbacks` body
    field either (LLM-BIFROST-010), so Bifrost's own opt-in substitution
    never triggers."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    body: dict = {"model": model, "messages": messages, "stream": False}
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if enable_thinking is not None:
        body["enable_thinking"] = enable_thinking
    if temperature is not None:
        body["temperature"] = temperature

    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            # Same tolerate-truncated-chunked-terminator workaround as
            # _chat_completion (observed in oMLX for large prompts).
            async with client.stream(
                "POST", f"{endpoint.rstrip('/')}/chat/completions", headers=headers, json=body
            ) as resp:
                chunks: list[bytes] = []
                try:
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                except httpx.RemoteProtocolError:
                    pass
                raw = b"".join(chunks)
        except httpx.TimeoutException as exc:
            raise asyncio.TimeoutError(str(exc)) from exc

    class _Resp:
        def __init__(self, status_code: int, content: bytes) -> None:
            self.status_code = status_code
            self.text = content.decode("utf-8", errors="replace")
        def json(self) -> dict:
            return json.loads(self.text)

    resp_obj = _Resp(resp.status_code, raw)
    _check_response_status(resp_obj)  # type: ignore[arg-type]
    data = resp_obj.json()
    choice = data["choices"][0]
    message = choice["message"]
    return (
        message.get("content") or "",
        data.get("usage", {}),
        choice.get("finish_reason"),
        message.get("reasoning_content"),
    )


async def _worker_call_with_retry(
    messages: list[dict],
    endpoint: str,
    model: str,
    timeout: float,
    api_key: str,
    max_retries: int,
    max_tokens: int | None = None,
    enable_thinking: bool | None = None,
    temperature: float | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, dict, str | None, str | None]:
    """Same retry shape as _call_with_retry: retry network/5xx failures up
    to max_retries with a flat 1s delay; never retry a 4xx."""
    last_exc: Exception = LLMUnavailableError("no attempts made")
    for attempt in range(max_retries + 1):
        try:
            return await _worker_chat_completion(
                messages=messages,
                endpoint=endpoint,
                model=model,
                timeout=timeout,
                api_key=api_key,
                max_tokens=max_tokens,
                enable_thinking=enable_thinking,
                temperature=temperature,
                extra_headers=extra_headers,
            )
        except (asyncio.TimeoutError, LLMUnavailableError) as exc:
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(1)
        except LLMGatewayError:
            raise
    raise LLMUnavailableError(f"All {max_retries + 1} attempts failed") from last_exc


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
) -> WorkerCompletionResult:
    """Worker-adapter completion (M4.1; M4D added `correlation` + fail-closed
    accounting via LiteLLM; M4D-R re-points both at Bifrost). `backend_name`
    must match a configured [[llm.backends]] entry's `name` field exactly
    (deterministic routing, M4.2 -- never "local"/"remote"/"auto", which
    select by list position for the diagnostic-plane call path above, not
    by name).

    Does no schema validation and no JSON parsing of the response content
    -- returns it verbatim in WorkerCompletionResult.content. The caller
    (modok llm-complete's CLI wrapper, and ultimately the controller) owns
    validating that content against whatever structured shape it asked
    for; this function's job is only to make the call, bound it, and
    report what actually happened, including on failure."""
    cfg = _load_config()
    backend = _select_backend_by_name(cfg, backend_name)
    resolved_timeout = timeout if timeout is not None else _get_timeout(cfg, "timeout_complete")
    resolved_retries = max_retries if max_retries is not None else int(cfg.get("max_retries", 2))

    # M4D-R (LLM-BIFROST-003/004/005/006, CTRL-PROP-018): fail closed before
    # ever making the call, not after. A Bifrost-accounted backend's budget
    # must be positively confirmed (never inferred from a healthy /health
    # response, and never inferred from an empty-but-unconfirmed budgets
    # array); a cloud-capable backend additionally requires MODOK's own
    # local admission ceiling to permit it, independent of Bifrost's state.
    extra_headers: dict[str, str] | None = None
    if backend["accounting"] == "bifrost":
        await _check_bifrost_budget_available(
            endpoint=backend["endpoint"], api_key=backend["api_key"], timeout=resolved_timeout
        )
        if correlation is not None:
            # LLM-BIFROST-007: three live-verified Bifrost headers, each
            # landing in its own indexed logs.db column -- see
            # docs/llds/llm-gateway.md for the full mapping table.
            extra_headers = {
                "x-request-id": correlation.request_id,
                "x-bf-session-id": correlation.run_id,
                "x-bf-agent-correlation-id": (
                    f"{correlation.project_slug}/{correlation.ticket_id}/retry{correlation.retry_count}"
                ),
            }
    if backend["cloud_capable"]:
        _check_local_admission_ceiling(cfg)

    content, usage_raw, finish_reason, reasoning_content = await _worker_call_with_retry(
        messages=messages,
        endpoint=backend["endpoint"],
        model=backend["model"],
        timeout=resolved_timeout,
        api_key=backend["api_key"],
        max_retries=resolved_retries,
        max_tokens=max_tokens,
        enable_thinking=enable_thinking,
        temperature=temperature,
        extra_headers=extra_headers,
    )

    usage = CompletionUsage(
        prompt_tokens=usage_raw.get("prompt_tokens"),
        completion_tokens=usage_raw.get("completion_tokens"),
        total_tokens=usage_raw.get("total_tokens"),
        reasoning_tokens=(usage_raw.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        time_to_first_token=usage_raw.get("time_to_first_token"),
        total_time=usage_raw.get("total_time"),
        prompt_tokens_per_second=usage_raw.get("prompt_tokens_per_second"),
        generation_tokens_per_second=usage_raw.get("generation_tokens_per_second"),
    )
    return WorkerCompletionResult(
        content=content,
        backend_name=backend_name,
        model=backend["model"],
        finish_reason=finish_reason,
        usage=usage,
        reasoning_content=reasoning_content,
    )


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------


def _validate_ticket(data: dict, raw: str) -> TicketParseResult:
    expected = {
        "feature_slugs",
        "feature_slug",
        "error_signatures",
        "environment",
        "symptoms",
        "confidence",
    }
    if not expected.intersection(data.keys()):
        raise ValueError(
            f"response contains none of the expected ticket fields: {list(data.keys())}"
        )
    # Accept both new list form and legacy single-slug form
    raw_slugs = data.get("feature_slugs") or []
    if not isinstance(raw_slugs, list):
        raw_slugs = [raw_slugs] if raw_slugs else []
    legacy = data.get("feature_slug")
    if legacy and legacy not in raw_slugs:
        raw_slugs.append(legacy)
    return TicketParseResult(
        feature_slugs=raw_slugs,
        error_signatures=list(data.get("error_signatures", [])),
        environment=dict(data.get("environment", {})),
        symptoms=list(data.get("symptoms", [])),
        confidence=float(data.get("confidence", 0.0)),
        raw_response=raw,
        mentioned_files=list(data.get("mentioned_files", [])),
    )


def _validate_metadata(data: dict, raw: str) -> MetadataProposal:
    if "proposed_fields" not in data:
        raise ValueError("missing proposed_fields")
    return MetadataProposal(
        proposed_fields=dict(data["proposed_fields"]),
        confidence=float(data.get("confidence", 0.0)),
        evidence=str(data.get("evidence", "")),
        raw_response=raw,
    )


def _validate_similarity(data: dict, raw: str) -> list[SimilarityProposal]:
    proposals = data.get("proposals", [])
    if not isinstance(proposals, list):
        raise ValueError("proposals must be a list")
    return [
        SimilarityProposal(
            known_issue_id=str(p["known_issue_id"]),
            score=float(p.get("score", 0.0)),
            method="llm",
            evidence_anchors=list(p.get("evidence_anchors", [])),
            raw_response=json.dumps(p),
        )
        for p in proposals
    ]


def _validate_summary(data: dict, raw: str) -> str:
    summary = data.get("summary")
    if not summary or not isinstance(summary, str):
        raise ValueError("missing or invalid summary field")
    return summary


# ---------------------------------------------------------------------------
# Synchronous enrich calls (registry proposal — sequential, no asyncio)
# ---------------------------------------------------------------------------


def _ollama_enrich_call(
    messages: list[dict],
    endpoint: str,
    model: str,
    timeout: float,
    num_ctx: int = 8192,
    temperature: float | None = None,
) -> dict:
    """Sync Ollama native /api/chat call for section enrichment. Returns parsed JSON dict."""
    options: dict = {"num_ctx": num_ctx}
    if temperature is not None:
        options["temperature"] = temperature
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "format": "json",
        "options": options,
    }
    try:
        resp = httpx.post(
            f"{endpoint.rstrip('/')}/api/chat",
            headers={"Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise LLMUnavailableError(f"Timeout after {timeout}s") from exc
    except httpx.RequestError as exc:
        raise LLMUnavailableError(f"Request failed: {exc}") from exc

    _check_response_status(resp)
    content = resp.json()["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        parsed = _extract_json(content)
        if parsed is None:
            raise LLMResponseError(f"No JSON in response: {content[:200]!r}")
        return parsed


def _openai_enrich_call(
    messages: list[dict],
    endpoint: str,
    model: str,
    timeout: float,
    api_key: str = "",
) -> dict:
    """Sync OpenAI-compatible call for section enrichment. Returns parsed JSON dict."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body = {
        "model": model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    try:
        with httpx.stream(
            "POST",
            f"{endpoint.rstrip('/')}/chat/completions",
            headers=headers,
            json=body,
            timeout=timeout,
        ) as resp:
            chunks: list[bytes] = []
            try:
                for chunk in resp.iter_bytes():
                    chunks.append(chunk)
            except httpx.RemoteProtocolError:
                pass  # incomplete chunked terminator — body is already complete
            raw = b"".join(chunks)
            status_code = resp.status_code
    except httpx.TimeoutException as exc:
        raise LLMUnavailableError(f"Timeout after {timeout}s") from exc
    except httpx.RequestError as exc:
        raise LLMUnavailableError(f"Request failed: {exc}") from exc

    class _Resp:
        def __init__(self, sc: int, content: bytes) -> None:
            self.status_code = sc
            self.text = content.decode("utf-8", errors="replace")

    _check_response_status(_Resp(status_code, raw))  # type: ignore[arg-type]
    content = json.loads(raw)["choices"][0]["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        parsed = _extract_json(content)
        if parsed is None:
            raise LLMResponseError(f"No JSON in response: {content[:200]!r}")
        return parsed


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------


def _cfg_llm_to_dict(cfg_llm: Any) -> dict:
    """Convert an LLMConfig object or plain dict to a gateway cfg dict."""
    if isinstance(cfg_llm, dict):
        return cfg_llm
    # LLMConfig object — extract backends list or fall back to flat attrs
    backends = getattr(cfg_llm, "backends", None)
    if backends:
        return {"backends": [b.model_dump() if hasattr(b, "model_dump") else dict(b) for b in backends]}
    return {
        "local_endpoint": getattr(cfg_llm, "local_endpoint", "http://localhost:11434"),
        "local_model": getattr(cfg_llm, "local_model", "llama3.2"),
        "remote_endpoint": getattr(cfg_llm, "remote_endpoint", ""),
        "remote_model": getattr(cfg_llm, "remote_model", ""),
        "remote_api_key": getattr(cfg_llm, "remote_api_key", ""),
    }


def _sync_enrich_call(
    messages: list[dict],
    backend: dict,
    timeout: float,
    num_ctx: int | None = None,
    temperature: float | None = None,
) -> dict:
    """Dispatch a single sync enrichment call based on backend protocol."""
    if backend["native_ollama"]:
        return _ollama_enrich_call(
            messages=messages,
            endpoint=backend["endpoint"],
            model=backend["model"],
            timeout=timeout,
            num_ctx=num_ctx if num_ctx is not None else 8192,
            temperature=temperature,
        )
    return _openai_enrich_call(
        messages=messages,
        endpoint=backend["endpoint"],
        model=backend["model"],
        timeout=timeout,
        api_key=backend["api_key"],
    )


def enrich_section(section: Any, cfg_llm: Any) -> Any:
    # @spec RP-ENRICH-001, RP-ENRICH-005, RP-ENRICH-006, RP-ENRICH-007, RP-ENRICH-008
    from modok.registry.proposal import EnrichSectionResult

    timeout = getattr(cfg_llm, "timeout_propose_registry", None)
    if timeout is None:
        timeout = getattr(cfg_llm, "timeout_seconds", 60)
    timeout = float(timeout)

    cfg_dict = _cfg_llm_to_dict(cfg_llm)
    backends = _resolve_backends(cfg_dict)

    messages = [
        {"role": "system", "content": prompts.ENRICH_SECTION_SYSTEM},
        {"role": "user", "content": f"Section heading: {section.heading}\n\n{section.body}"},
    ]

    data = _sync_enrich_call(messages, backends[0], timeout)

    return EnrichSectionResult(
        features=list(data.get("features", [])),
        modules=list(data.get("modules", [])),
        error_signatures=list(data.get("error_signatures", [])),
        known_issues=list(data.get("known_issues", [])),
        failure_modes=list(data.get("failure_modes", [])),
        decisions=list(data.get("decisions", [])),
        observation_events=list(data.get("observation_events", [])),
    )


def normalise_candidates(
    candidates: list,
    field_type: str,
    cfg_llm: Any,
    counterexamples: list | None = None,
) -> list:
    # @spec RN-NORM-001, RN-NORM-002
    import yaml as _yaml

    timeout = getattr(cfg_llm, "timeout_propose_registry", None)
    if timeout is None:
        timeout = getattr(cfg_llm, "timeout_seconds", 60)
    timeout = float(timeout)

    cfg_dict = _cfg_llm_to_dict(cfg_llm)
    backends = _resolve_backends(cfg_dict)

    # Send only names to cut output tokens — no descriptions needed for normalisation
    name_key = "normalized_error" if field_type == "errors" else "name"
    name_list = [c.get(name_key, "") for c in candidates if c.get(name_key)]

    user_parts = [
        f"field: {field_type}",
        "",
        _yaml.dump({"candidates": name_list}, default_flow_style=False, allow_unicode=True),
    ]
    if counterexamples:
        ce_names = [
            v.get(name_key, "")
            for v in counterexamples
            if not v.get("_empty_output") and v.get(name_key, "")
        ]
        if ce_names:
            user_parts += [
                "COUNTEREXAMPLES (these violate constraints — do not re-introduce them):",
                _yaml.dump(ce_names, default_flow_style=False, allow_unicode=True),
            ]
    user_content = "\n".join(user_parts)

    messages = [
        {"role": "system", "content": prompts.NORMALISE_REGISTRY_SYSTEM},
        {"role": "user", "content": user_content},
    ]

    raw = _sync_enrich_call(messages, backends[0], timeout, num_ctx=131072, temperature=0)

    # Extract list from response
    if isinstance(raw, list):
        raw_list = raw
    elif isinstance(raw, dict):
        raw_list = raw.get("entries", raw.get(field_type, raw.get("candidates", [])))
    else:
        raw_list = []

    # Convert strings to dicts for downstream verification
    result = []
    for item in raw_list:
        if isinstance(item, str):
            if field_type == "errors":
                result.append({"normalized_error": item, "description": ""})
            else:
                result.append({"name": item, "description": ""})
        elif isinstance(item, dict):
            result.append(item)
    return result


async def parse_ticket(
    raw_text: str,
    project_slug: str,
    backend: str = "local",
    valid_slugs: list[str] | None = None,
    feature_slugs: list[str] | None = None,
    module_slugs: list[str] | None = None,
    feature_descriptions: dict[str, str] | None = None,
    module_descriptions: dict[str, str] | None = None,
    module_elements: dict[str, list[str]] | None = None,
    module_source_files: dict[str, list[str]] | None = None,
) -> TicketParseResult:
    _MAX_TICKET_CHARS = 1500

    cfg = _load_config()
    timeout = _get_timeout(cfg, "timeout_parse_ticket")
    max_retries = int(cfg.get("max_retries", 2))

    # Truncate long tickets — anchor information is in the summary/header.
    # File listings in ticket bodies are already handled by _pre_match_modules.
    if len(raw_text) > _MAX_TICKET_CHARS:
        raw_text = raw_text[:_MAX_TICKET_CHARS] + "\n[...truncated]"

    def _fmt_feature(slug: str) -> str:
        desc = (feature_descriptions or {}).get(slug, "")
        return f"  - {slug}: {desc}" if desc else f"  - {slug}"

    def _fmt_module(slug: str) -> str:
        desc = (module_descriptions or {}).get(slug, "")
        files = (module_source_files or {}).get(slug, [])
        elems = (module_elements or {}).get(slug, [])
        files_str = f"; files: {', '.join(files[:10])}" if files else ""
        elems_str = f"; code: {', '.join(elems)}" if elems else ""
        return (
            f"  - {slug}: {desc}{files_str}{elems_str}"
            if (desc or files_str or elems_str)
            else f"  - {slug}"
        )

    feature_slug_list = (
        "\n".join(_fmt_feature(s) for s in (feature_slugs or [])) or "  (none registered)"
    )
    module_slug_list = (
        "\n".join(_fmt_module(s) for s in (module_slugs or [])) or "  (none registered)"
    )
    messages = [
        {
            "role": "system",
            "content": prompts.PARSE_TICKET_SYSTEM.format(
                project_slug=project_slug,
                feature_slug_list=feature_slug_list,
                module_slug_list=module_slug_list,
            ),
        },
        {"role": "user", "content": f"<ticket>\n{raw_text}\n</ticket>"},
    ]
    response_format = {"type": "json_object"}

    result = await _dispatch_async(
        messages, response_format, timeout, cfg, backend, _validate_ticket, max_retries
    )
    if valid_slugs:
        result.feature_slugs = [s for s in result.feature_slugs if s in valid_slugs]
    return result


async def propose_metadata(
    doc_path: Path,
    frontmatter: dict,
    missing_fields: list[str],
    repair_context: list[dict] | None = None,
    backend: str = "local",
) -> MetadataProposal:
    # @spec LLM-META-005, LLM-META-006, LLM-META-007
    cfg = _load_config()
    timeout = _get_timeout(cfg, "timeout_propose_metadata")
    max_retries = int(cfg.get("max_retries", 2))
    user_content = (
        f"Doc: {doc_path}\n"
        f"Current frontmatter: {json.dumps(frontmatter)}\n"
        f"Missing fields: {', '.join(missing_fields)}"
    )
    if repair_context:
        import yaml as _yaml

        user_content += f"\n\nCounterexamples from previous attempt:\n{_yaml.dump(repair_context, default_flow_style=False)}"
    system = (
        prompts.PROPOSE_METADATA_REPAIR_SYSTEM
        if repair_context
        else prompts.PROPOSE_METADATA_SYSTEM
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
    response_format = {"type": "json_object"}

    return await _dispatch_async(
        messages, response_format, timeout, cfg, backend, _validate_metadata, max_retries
    )


async def propose_similarity(
    issue: CustomerIssue,
    candidates: list[KnownIssueSummary],
    backend: str = "local",
) -> list[SimilarityProposal]:
    if not candidates:
        return []

    cfg = _load_config()
    timeout = _get_timeout(cfg, "timeout_propose_similarity")
    max_retries = int(cfg.get("max_retries", 2))

    candidates_text = "\n".join(
        f"- id: {c.known_issue_id}\n  summary: {c.summary}\n  errors: {c.error_signatures}"
        for c in candidates
    )
    user_content = f"Customer issue: {issue.summary}\n\nKnown issues:\n{candidates_text}"
    messages = [
        {"role": "system", "content": prompts.PROPOSE_SIMILARITY_SYSTEM},
        {"role": "user", "content": user_content},
    ]
    response_format = {"type": "json_object"}

    return await _dispatch_async(
        messages, response_format, timeout, cfg, backend, _validate_similarity, max_retries
    )


# @spec LLM-SUMM-001, LLM-SUMM-002, LLM-SUMM-003, LLM-SUMM-004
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
) -> str:
    cfg = _load_config()
    timeout = _get_timeout(cfg, "timeout_summarise_packet")
    max_retries = int(cfg.get("max_retries", 2))

    modules_line = ", ".join(module_slugs) if module_slugs else "unknown"
    files_block = "\n".join(f"  {f}" for f in relevant_files) if relevant_files else "  (none)"
    tests_block = "\n".join(f"  {f}" for f in relevant_tests) if relevant_tests else "  (none)"
    commits_block = (
        "\n".join(
            f"  {c.get('timestamp', '')[:10]}  {c.get('author_name', '')}:  {c.get('message', '')}"
            for c in recent_commits[:5]
        )
        if recent_commits
        else "  (none)"
    )
    errors_line = "; ".join(error_signatures) if error_signatures else "(none)"
    symptoms_line = "; ".join(symptoms) if symptoms else "(none)"
    issues_line = "; ".join(known_issues) if known_issues else "none"
    elements_line = ", ".join(matched_elements) if matched_elements else "(none)"

    user_content = (
        f"<issue>\n{issue_text}\n</issue>\n\n"
        f"Module: {modules_line}\n"
        f"Errors: {errors_line}\n"
        f"Symptoms: {symptoms_line}\n"
        f"Matched elements: {elements_line}\n\n"
        f"Files:\n{files_block}\n\n"
        f"Tests:\n{tests_block}\n\n"
        f"Recent commits:\n{commits_block}\n\n"
        f"Known issues: {issues_line}"
    )
    messages = [
        {"role": "system", "content": prompts.SUMMARISE_PACKET_SYSTEM},
        {"role": "user", "content": user_content},
    ]
    response_format = {"type": "json_object"}

    return await _dispatch_async(
        messages, response_format, timeout, cfg, backend, _validate_summary, max_retries
    )
