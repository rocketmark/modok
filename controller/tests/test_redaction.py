"""Tests for modok_controller.redaction. Written before implementation
(Phase 5)."""

from __future__ import annotations

from modok_controller.redaction import redact, truncate


# @spec CTRL-RED-001
def test_redacts_github_token():
    text = "token is ghp_abcdefghijklmnopqrstuvwxyz0123456789 end"
    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in redact(text)
    assert "<redacted:github-token>" in redact(text)


# @spec CTRL-RED-002
def test_redacts_aws_key():
    text = "key=AKIAABCDEFGHIJKLMNOP done"
    assert "AKIAABCDEFGHIJKLMNOP" not in redact(text)
    assert "<redacted:aws-key>" in redact(text)


# @spec CTRL-RED-003
def test_redacts_bearer_token_preserving_prefix():
    text = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"
    out = redact(text)
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in out
    assert "Bearer <redacted:bearer-token>" in out


# @spec CTRL-RED-004
def test_redacts_pem_private_key_block():
    text = (
        "before\n-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK...\n"
        "-----END RSA PRIVATE KEY-----\nafter"
    )
    out = redact(text)
    assert "MIIBOgIBAAJBAK" not in out
    assert "<redacted:private-key>" in out
    assert "before" in out and "after" in out


# @spec CTRL-RED-005
def test_leaves_unrelated_text_unchanged():
    text = "nothing secret here, just a normal log line"
    assert redact(text) == text


# @spec CTRL-RED-006
def test_truncate_no_op_when_under_limit():
    text = "short"
    assert truncate(text, max_bytes=1000) == text


# @spec CTRL-RED-007
def test_truncate_cuts_and_marks_when_over_limit():
    text = "x" * 100
    out = truncate(text, max_bytes=10)
    assert len(out.encode("utf-8")) <= 10 + len("\n... [truncated]")
    assert "[truncated]" in out
