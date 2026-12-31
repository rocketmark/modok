"""Per-project read-only metrics (M3.7). Node/edge counts and stale
(orphaned) reference counts, scoped to one project. Disk/RSS and
controller-side retrieval/packet metrics are measured separately (see
docs/llds/ingestion-pipeline.md § Per-Project Metrics (M3.7)) -- this
module covers only what's queryable from Quine itself.

@spec SI-METRICS-001, SI-METRICS-002
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from modok.ingestion.retention_report import find_orphaned_doc_sections


@dataclass(frozen=True)
class ProjectMetrics:
    project_slug: str
    node_counts_by_type: dict[str, int]
    edge_counts_by_type: dict[str, int]
    total_nodes: int
    total_edges: int
    orphaned_doc_sections: int


# @spec SI-METRICS-001
async def collect_project_metrics(client: Any, project_slug: str) -> ProjectMetrics:
    """Read-only. Issues only MATCH/RETURN queries -- never writes."""
    node_rows = await client.query(
        "MATCH (n) WHERE n.project_slug = $p RETURN n.node_type AS t, count(n) AS c ORDER BY t",
        {"p": project_slug},
    )
    node_counts = {row[0]: row[1] for row in node_rows if row[0] is not None}

    edge_rows = await client.query(
        "MATCH (a)-[r]->() WHERE a.project_slug = $p RETURN type(r) AS t, count(r) AS c ORDER BY t",
        {"p": project_slug},
    )
    edge_counts = {row[0]: row[1] for row in edge_rows if row[0] is not None}

    orphans = await find_orphaned_doc_sections(client, project_slug)

    return ProjectMetrics(
        project_slug=project_slug,
        node_counts_by_type=node_counts,
        edge_counts_by_type=edge_counts,
        total_nodes=sum(node_counts.values()),
        total_edges=sum(edge_counts.values()),
        orphaned_doc_sections=len(orphans),
    )
