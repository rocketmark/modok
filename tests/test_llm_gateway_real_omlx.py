"""Real, unmocked calls to the local oMLX server (M4.1/M4.6).

The M4 audit found zero precedent anywhere in this repo for a test that
makes an actual network call to a real model server -- every existing
LLM-gateway test mocks the HTTP-calling layer. Per explicit instruction
("test against real local models, not just mocked inference responses"),
this file establishes that convention: skip (not fail) when the configured
backend isn't reachable, so CI and machines without oMLX running stay
green, but a developer with the real server up gets real coverage.
"""

from __future__ import annotations

import httpx
import pytest

from modok.llm.errors import LLMConfigError
from modok.llm.gateway import _load_config, _resolve_backends, complete

_WORKER_BACKEND_NAME = "local-mlx-qwen"


def _configured_worker_backend() -> dict | None:
    cfg = _load_config()
    try:
        backends = _resolve_backends(cfg)
    except LLMConfigError:
        # M4D-R: a real ~/.modok/config.toml mid-migration (e.g. still
        # carrying a superseded accounting="litellm" entry alongside this
        # backend) makes the whole list unresolvable -- same as "not
        # configured" from this skip-gracefully test's point of view, not
        # a reason to fail collection entirely.
        return None
    for b in backends:
        if b["name"] == _WORKER_BACKEND_NAME:
            return b
    return None


def _reachable(backend: dict) -> bool:
    try:
        headers = {}
        if backend["api_key"]:
            headers["Authorization"] = f"Bearer {backend['api_key']}"
        resp = httpx.get(f"{backend['endpoint'].rstrip('/')}/models", headers=headers, timeout=3)
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


_backend = _configured_worker_backend()
_skip_reason = (
    f"no [[llm.backends]] entry named {_WORKER_BACKEND_NAME!r} configured"
    if _backend is None
    else f"oMLX not reachable at {_backend['endpoint']}"
)
_available = _backend is not None and _reachable(_backend)


pytestmark = pytest.mark.skipif(not _available, reason=_skip_reason)


# @spec LLM-WORKER-001, LLM-WORKER-005, LLM-WORKER-006
@pytest.mark.asyncio
async def test_real_completion_against_configured_worker_backend():
    result = await complete(
        [{"role": "user", "content": "Reply with exactly the single word: OK"}],
        backend_name=_WORKER_BACKEND_NAME,
        max_tokens=20,
        enable_thinking=False,
        temperature=0,
        timeout=120,
    )

    assert result.backend_name == _WORKER_BACKEND_NAME
    assert isinstance(result.content, str) and result.content.strip() != ""
    # A real backend reports at least some usage fields -- this is the
    # thing a mocked test structurally cannot verify.
    assert result.usage.completion_tokens is not None


# @spec LLM-WORKER-003
@pytest.mark.asyncio
async def test_real_enable_thinking_false_suppresses_reasoning_content():
    """Empirically confirmed during M4.1 design: without enable_thinking,
    Qwen3.8-27B-4bit spends its token budget on reasoning_content before
    ever producing an answer. This pins that enable_thinking=False
    actually prevents that, against the real server."""
    result = await complete(
        [{"role": "user", "content": "Say OK."}],
        backend_name=_WORKER_BACKEND_NAME,
        max_tokens=20,
        enable_thinking=False,
        temperature=0,
        timeout=120,
    )

    assert result.reasoning_content is None or result.reasoning_content == ""
    assert result.content.strip() != ""
