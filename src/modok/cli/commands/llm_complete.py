"""modok llm-complete command (M4.1). Thin CLI wrapper around the existing
LLM gateway's worker-adapter completion path -- the only sanctioned way the
controller plane reaches oMLX (ADR-0001, ADR-0011: never a direct import of
modok.llm.gateway). Always emits JSON unconditionally, no --json flag --
same convention as `retrieve` (docs/llds/cli-json-contract.md), since this
command has no legitimate human-readable use; it exists only for the
controller's subprocess boundary.
"""
# @spec LLM-CLI-001, LLM-CLI-002, LLM-CLI-003

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path

import click

from modok.cli.output import json_out
from modok.llm.errors import LLMGatewayError
from modok.llm.gateway import complete


@click.command("llm-complete")
@click.option("--backend-name", required=True, help="Configured [[llm.backends]] name to use.")
@click.option(
    "--input-file",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON file containing {\"messages\": [...]}.",
)
@click.option("--max-tokens", type=int, default=None)
@click.option("--enable-thinking/--disable-thinking", "enable_thinking", default=None)
@click.option("--temperature", type=float, default=None)
@click.option("--timeout", "timeout_seconds", type=float, default=None)
@click.option("--max-retries", type=int, default=None)
def llm_complete_cmd(
    backend_name: str,
    input_file: Path,
    max_tokens: int | None,
    enable_thinking: bool | None,
    temperature: float | None,
    timeout_seconds: float | None,
    max_retries: int | None,
) -> None:
    """Call a named local-model backend and print the result as JSON.

    Does no schema validation of the model's response -- the caller owns
    that (ADR-0001: a "patch proposal" shape is an execution-plane
    concept, not a diagnostic-plane one). Exits non-zero with nothing
    printed to stdout on any failure (LLM-CLI-003), so a caller observing
    a non-zero exit never has to parse partial output.
    """
    try:
        payload = json.loads(input_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        click.echo(f"could not read --input-file: {exc}", err=True)
        raise SystemExit(1)

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        click.echo("--input-file must contain a non-empty 'messages' list", err=True)
        raise SystemExit(1)

    try:
        result = asyncio.run(
            complete(
                messages,
                backend_name=backend_name,
                max_tokens=max_tokens,
                enable_thinking=enable_thinking,
                temperature=temperature,
                timeout=timeout_seconds,
                max_retries=max_retries,
            )
        )
    except LLMGatewayError as exc:
        click.echo(f"llm-complete failed: {exc}", err=True)
        raise SystemExit(1)

    # @spec LLM-CLI-002
    click.echo(json_out(dataclasses.asdict(result)))
