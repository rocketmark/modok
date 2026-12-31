"""Subprocess boundary to the diagnostic plane's CLI/JSON contract.

Never imports modok.* -- docs/adr/0001-controller-plane-separation.md,
docs/adr/0002-cli-json-service-boundary.md.

@spec CTRL-CLI-001, CTRL-CLI-002, CTRL-CLI-003, CTRL-CLI-004, CTRL-CLI-005
"""

from __future__ import annotations

import json
import subprocess

SUPPORTED_SCHEMA_VERSION = 1


class ModokCliError(Exception):
    """Raised when a `modok` CLI subprocess call fails, times out, or
    returns unparseable or unversioned JSON."""


def call_modok_json(args: list[str], *, timeout: float = 30.0) -> dict:
    """Run `modok <args>`, parse and return the JSON object.

    `args` must already include whatever makes the target subcommand emit
    JSON -- e.g. `--json` for `recall`/`events`, nothing at all for
    `retrieve` (which has no such flag and always emits JSON; see
    docs/llds/cli-json-contract.md). This module does not assume every
    modok subcommand shares the same flag convention -- a prior version
    unconditionally appended `--json`, which broke `retrieve` (a real,
    previously undetected bug: "No such option: --json"), discovered via
    M3.7's live measurement against the real stagehand project rather than
    any mocked-subprocess test, since every existing test mocked
    subprocess.run itself and never exercised the real command line.

    Raises ModokCliError on timeout, non-zero exit, malformed JSON, or a
    missing/unsupported schema_version -- never returns a value a caller
    could mistake for a successful, versioned result.
    """
    command = ["modok", *args]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ModokCliError(f"modok {' '.join(args)} timed out after {timeout}s") from exc

    if result.returncode != 0:
        raise ModokCliError(
            f"modok {' '.join(args)} exited {result.returncode}: {result.stderr.strip()}"
        )

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ModokCliError(f"modok {' '.join(args)} produced malformed JSON") from exc

    if "schema_version" not in payload:
        raise ModokCliError(f"modok {' '.join(args)} produced JSON with no schema_version")
    if payload["schema_version"] != SUPPORTED_SCHEMA_VERSION:
        raise ModokCliError(
            f"modok {' '.join(args)} returned unsupported schema_version "
            f"{payload['schema_version']!r} (expected {SUPPORTED_SCHEMA_VERSION})"
        )

    return payload
