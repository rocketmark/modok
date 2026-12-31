"""Tests for modok_controller.worker_adapter (M4.2). Each test cites its
EARS spec via @spec."""

from __future__ import annotations

import json

from modok_controller.context_compiler import ContextReference
from modok_controller.work_packet import WorkPacket
from modok_controller.worker_adapter import (
    WORKER_BACKEND_NAME,
    WORKER_ENABLE_THINKING,
    build_worker_messages,
    invoke_worker,
)


def _packet(**overrides) -> WorkPacket:
    defaults = dict(
        schema_version=1,
        packet_id="p-1",
        run_id="run-1",
        project_slug="stagehand",
        ticket_id="1001",
        pinned_commit="abc123",
        objective="Fix the widget.",
        acceptance_criteria=("Tests pass",),
        allowed_paths=("widget.py",),
        references=(
            ContextReference(kind="code", path="widget.py", status="resolved", excerpt="def f(): pass"),
        ),
        spec_references=("WIDGET-001",),
        tool_names=("read_file",),
        output_schema="diff",
        verification_commands=("pytest",),
        token_estimate=100,
        created_at="2026-01-01T00:00:00Z",
    )
    defaults.update(overrides)
    return WorkPacket(**defaults)


# @spec CTRL-ROUTE-002
def test_build_worker_messages_includes_objective_and_allowed_paths():
    messages = build_worker_messages(_packet())
    user_content = messages[-1]["content"]
    assert "Fix the widget." in user_content
    assert "widget.py" in user_content
    assert "abc123" in user_content


# @spec CTRL-ROUTE-002
def test_build_worker_messages_marks_stale_reference_reason_not_content():
    stale_ref = ContextReference(
        kind="code", path="gone.py", status="stale", reason="file not found: gone.py"
    )
    messages = build_worker_messages(_packet(references=(stale_ref,)))
    user_content = messages[-1]["content"]
    assert "file not found" in user_content
    assert "[stale]" in user_content


# @spec CTRL-ROUTE-001, CTRL-ROUTE-005
def test_invoke_worker_calls_llm_complete_with_worker_backend_and_disabled_thinking():
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["args"] = args
        return {
            "content": '{"ok": true}',
            "model": "Qwen3.8-27B-4bit",
            "backend_name": WORKER_BACKEND_NAME,
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 10},
        }

    result = invoke_worker(
        _packet(),
        modok_call=fake_modok_call,
        write_input_file=lambda messages: "/tmp/fake-input.json",
    )

    args = captured["args"]
    assert args[0] == "llm-complete"
    assert "--backend-name" in args and args[args.index("--backend-name") + 1] == WORKER_BACKEND_NAME
    assert "--disable-thinking" in args  # WORKER_ENABLE_THINKING is False by default
    assert result.raw_content == '{"ok": true}'
    assert result.usage == {"prompt_tokens": 10}


# @spec CTRL-ROUTE-003
def test_invoke_worker_respects_enable_thinking_override():
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["args"] = args
        return {
            "content": "x",
            "model": "m",
            "backend_name": "b",
            "finish_reason": "stop",
            "usage": {},
        }

    invoke_worker(
        _packet(),
        enable_thinking=True,
        modok_call=fake_modok_call,
        write_input_file=lambda messages: "/tmp/fake-input.json",
    )

    assert "--enable-thinking" in captured["args"]
    assert "--disable-thinking" not in captured["args"]


# @spec CTRL-ROUTE-004
def test_invoke_worker_writes_messages_to_input_file():
    written = {}

    def fake_write(messages):
        written["messages"] = messages
        return "/tmp/fake-input.json"

    def fake_modok_call(args, **kwargs):
        assert args[args.index("--input-file") + 1] == "/tmp/fake-input.json"
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(_packet(), modok_call=fake_modok_call, write_input_file=fake_write)

    assert written["messages"][0]["role"] == "system"
    assert written["messages"][1]["role"] == "user"


# @spec CTRL-ROUTE-004
def test_invoke_worker_real_write_input_file_produces_readable_json(tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    def fake_modok_call(args, **kwargs):
        input_path = args[args.index("--input-file") + 1]
        with open(input_path) as f:
            data = json.load(f)
        assert data["messages"][0]["role"] == "system"
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(_packet(), modok_call=fake_modok_call)


# @spec CTRL-ROUTE-006
def test_invoke_worker_passes_subprocess_timeout_longer_than_inner_timeout():
    """Regression test: a prior version passed --timeout to the inner
    `modok llm-complete` call but never raised call_modok_json's own
    30s-default subprocess-wait timeout to match -- a real worker call
    with a generous inner timeout was still killed after 30s. Found via
    M4.6's real benchmark run, not a mocked test."""
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["kwargs"] = kwargs
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(
        _packet(),
        timeout=180.0,
        modok_call=fake_modok_call,
        write_input_file=lambda messages: "/tmp/fake-input.json",
    )

    assert captured["kwargs"]["timeout"] >= 180.0


# @spec CTRL-ROUTE-007
def test_invoke_worker_defaults_to_temperature_zero():
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["args"] = args
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(_packet(), modok_call=fake_modok_call, write_input_file=lambda messages: "/tmp/fake-input.json")

    args = captured["args"]
    assert args[args.index("--temperature") + 1] == "0.0"


# @spec LLM-LITELLM-005 (M4D)
def test_invoke_worker_passes_correlation_identifiers_from_packet_and_retry_count():
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["args"] = args
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(
        _packet(project_slug="stagehand", ticket_id="1001", run_id="run-7"),
        retry_count=3,
        modok_call=fake_modok_call,
        write_input_file=lambda messages: "/tmp/fake-input.json",
    )

    args = captured["args"]
    assert args[args.index("--project-slug") + 1] == "stagehand"
    assert args[args.index("--ticket-id") + 1] == "1001"
    assert args[args.index("--run-id") + 1] == "run-7"
    assert args[args.index("--retry-count") + 1] == "3"


# @spec LLM-LITELLM-005 (M4D)
def test_invoke_worker_retry_count_defaults_to_zero():
    captured = {}

    def fake_modok_call(args, **kwargs):
        captured["args"] = args
        return {"content": "x", "model": "m", "backend_name": "b", "finish_reason": "stop", "usage": {}}

    invoke_worker(_packet(), modok_call=fake_modok_call, write_input_file=lambda messages: "/tmp/fake-input.json")

    args = captured["args"]
    assert args[args.index("--retry-count") + 1] == "0"
