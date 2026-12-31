"""modok metrics command (M3.7). Read-only; measures, never writes."""
# @spec SI-METRICS-001, SI-METRICS-002, SI-METRICS-003

from __future__ import annotations

import asyncio

import click

from modok.cli.config import ModokConfig
from modok.cli.commands._output import require_quine
from modok.cli.output import json_out
from modok.ingestion.metrics import collect_project_metrics
from modok.quine.client import QuineClient


@click.command("metrics")
@click.option("--project", required=True, help="Project slug.")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output as JSON.")
def metrics_cmd(project: str, as_json: bool) -> None:
    """Report node/edge counts by type and orphaned-DocSection count for a
    project. Read-only. Does not measure controller-side retrieval latency
    or work-packet token distribution -- those require actually running
    compile_context/pack_work_packet against a real ticket and repo; see
    docs/llds/ingestion-pipeline.md § Per-Project Metrics (M3.7)."""
    config = ModokConfig.load()
    config.project(project)

    client = require_quine(config, QuineClient)
    metrics = asyncio.run(collect_project_metrics(client, project))

    if as_json:
        click.echo(
            json_out(
                {
                    "project": project,
                    "total_nodes": metrics.total_nodes,
                    "total_edges": metrics.total_edges,
                    "node_counts_by_type": metrics.node_counts_by_type,
                    "edge_counts_by_type": metrics.edge_counts_by_type,
                    "orphaned_doc_sections": metrics.orphaned_doc_sections,
                }
            )
        )
        return

    click.echo(f"Metrics for '{project}':")
    click.echo(f"  Total nodes: {metrics.total_nodes}")
    for node_type, count in sorted(metrics.node_counts_by_type.items()):
        click.echo(f"    {node_type:<20}{count}")
    click.echo(f"  Total edges: {metrics.total_edges}")
    for edge_type, count in sorted(metrics.edge_counts_by_type.items()):
        click.echo(f"    {edge_type:<20}{count}")
    click.echo(f"  Orphaned DocSections: {metrics.orphaned_doc_sections}")
