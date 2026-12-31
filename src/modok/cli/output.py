"""Versioned JSON envelope for CLI commands whose stdout is a cross-process contract.

@spec CLI-JSON-001, CLI-JSON-002, CLI-JSON-003, CLI-JSON-005
"""

from __future__ import annotations

import json

CLI_JSON_SCHEMA_VERSION = 1


def json_out(obj: dict) -> str:
    """Serialize ``obj`` as the versioned CLI JSON contract envelope.

    Adds a top-level ``schema_version`` sibling key rather than wrapping
    ``obj`` in a nested envelope, so every existing consumer's direct field
    access (e.g. ``packet["anchors"]``) is unaffected by this addition —
    see docs/llds/cli-json-contract.md § Decisions & Alternatives.
    """
    return json.dumps({"schema_version": CLI_JSON_SCHEMA_VERSION, **obj})
