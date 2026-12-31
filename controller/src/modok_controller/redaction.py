"""Best-effort secret redaction. Not a security guarantee -- the real
control is environment allowlisting (docs/llds/ctrl-sandbox.md); this
catches known secret shapes that leak through anyway. See
docs/llds/ctrl-redaction.md.

@spec CTRL-RED-001 through CTRL-RED-007
"""

from __future__ import annotations

import re

_GITHUB_TOKEN = re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")
_AWS_KEY = re.compile(r"AKIA[0-9A-Z]{16}")
_BEARER = re.compile(r"Bearer [A-Za-z0-9._-]{20,}")
_PEM_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)

TRUNCATION_MARKER = "\n... [truncated]"


def redact(text: str) -> str:
    text = _PEM_BLOCK.sub("<redacted:private-key>", text)
    text = _GITHUB_TOKEN.sub("<redacted:github-token>", text)
    text = _AWS_KEY.sub("<redacted:aws-key>", text)
    text = _BEARER.sub("Bearer <redacted:bearer-token>", text)
    return text


def truncate(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated + TRUNCATION_MARKER
