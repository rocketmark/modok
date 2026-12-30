"""modok events command."""
# @spec SI-JOURNAL-012, SI-JOURNAL-013, SI-JOURNAL-014

from __future__ import annotations

import click

from modok.cli.config import ModokConfig
from modok.cli.output import json_out
from modok.ingestion.event_journal import read_since


@click.command("events")
@click.option("--project", required=True, help="Project slug.")
@click.option(
    "--since-cursor", "since_cursor", required=True, type=int, help="Journal cursor to read after."
)
@click.option("--limit", default=1000, type=int, help="Max rows to return.")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON.")
def events_cmd(project: str, since_cursor: int, limit: int, as_json: bool) -> None:
    """Read the durable event journal for a project, after a cursor position.

    Does not ping Quine and does not require it to be reachable -- this
    reads only the local event journal (SI-JOURNAL-013).
    """
    config = ModokConfig.load()
    config.project(project)  # validates slug; raises ClickException if unknown (SI-JOURNAL-014)

    result = read_since(project, since_cursor, limit=limit)

    if as_json:
        # @spec SI-JOURNAL-012
        click.echo(
            json_out(
                {
                    "project": project,
                    "entries": result.entries,
                    "next_cursor": result.next_cursor,
                    "gap_detected": result.gap_detected,
                    "invalid_cursor": result.invalid_cursor,
                    "earliest_available_cursor": result.earliest_available_cursor,
                }
            )
        )
        return

    if result.invalid_cursor:
        click.echo(f"invalid cursor: {since_cursor} does not correspond to any retained position")
        return
    if result.gap_detected:
        click.echo(
            f"gap detected: requested cursor {since_cursor} is before the retained window "
            f"(earliest available: {result.earliest_available_cursor})"
        )
        return
    click.echo(f"{len(result.entries)} entries, next_cursor={result.next_cursor}")
    for entry in result.entries:
        click.echo(f"  [{entry['journal_seq']}] {entry['kind']}  {entry['created_at']}")
