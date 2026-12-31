"""modok retention-report command (M3.3). Read-only; prunes nothing."""
# @spec SI-RETAIN-001, SI-RETAIN-002, SI-RETAIN-003

from __future__ import annotations

import asyncio

import click

from modok.cli.config import ModokConfig
from modok.cli.commands._output import require_quine
from modok.cli.output import json_out
from modok.ingestion.retention_report import find_orphaned_doc_sections
from modok.quine.client import QuineClient


@click.command("retention-report")
@click.option("--project", required=True, help="Project slug.")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON.")
def retention_report_cmd(project: str, as_json: bool) -> None:
    """Report orphaned DocSection nodes (no incoming DESCRIBED_BY or
    HAS_SECTION edge) for a project. Read-only -- no pruning or deletion is
    performed. Scoped to the reconstructable doc-structure index only;
    historical evidence node types (CustomerIssue, Investigation, CI/test
    history, dependency history, etc.) are out of scope for this report."""
    config = ModokConfig.load()
    config.project(project)  # validates slug; raises ClickException if unknown

    client = require_quine(config, QuineClient)
    orphans = asyncio.run(find_orphaned_doc_sections(client, project))

    if as_json:
        click.echo(
            json_out(
                {
                    "project": project,
                    "orphaned_doc_sections": [
                        {
                            "doc_path": o.doc_path,
                            "heading_slug": o.heading_slug,
                            "heading_text": o.heading_text,
                        }
                        for o in orphans
                    ],
                    "count": len(orphans),
                }
            )
        )
        return

    click.echo(f"Orphaned DocSection nodes for '{project}': {len(orphans)}")
    for o in orphans:
        click.echo(f"  {o.doc_path}#{o.heading_slug}  \"{o.heading_text}\"")
    if not orphans:
        click.echo("  (none)")
    click.echo(
        "\nThis report is read-only. No node was pruned or deleted. Scope: "
        "DocSection nodes only -- historical evidence (tickets, CI/test "
        "history, dependency history, investigations) is never in scope "
        "for this report."
    )
