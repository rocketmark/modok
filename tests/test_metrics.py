"""
Tests for modok.ingestion.metrics (M3.7). Written against FakeGraphClient.
"""

from __future__ import annotations

import pytest

from modok.ingestion.metrics import collect_project_metrics
from modok.quine.models import DocSection, Feature, File

from tests.fakes.graph_client import FakeGraphClient


# @spec SI-METRICS-001
@pytest.mark.asyncio
async def test_collect_project_metrics_counts_nodes_and_edges_by_type():
    client = FakeGraphClient()
    await client.upsert_node(
        Feature(node_type="Feature", project_slug="stagehand", feature_slug="shtp", name="shtp")
    )
    await client.upsert_node(
        File(node_type="File", project_slug="stagehand", repo_path="d.md", feature_slug="shtp")
    )
    await client.write_edge_by_parts(
        ("feature", "stagehand", "shtp"), "IMPLEMENTED_BY", ("module", "stagehand", "m")
    )

    metrics = await collect_project_metrics(client, "stagehand")

    assert metrics.node_counts_by_type == {"Feature": 1, "File": 1}
    assert metrics.total_nodes == 2
    assert metrics.edge_counts_by_type == {"IMPLEMENTED_BY": 1}
    assert metrics.total_edges == 1


# @spec SI-METRICS-002
@pytest.mark.asyncio
async def test_collect_project_metrics_includes_orphaned_doc_section_count():
    client = FakeGraphClient()
    await client.upsert_node(
        DocSection(
            node_type="DocSection",
            project_slug="stagehand",
            doc_path="d.md",
            heading_slug="gone",
            heading_text="Gone",
            doc_type="lld",
        )
    )

    metrics = await collect_project_metrics(client, "stagehand")

    assert metrics.orphaned_doc_sections == 1


# @spec SI-METRICS-001
@pytest.mark.asyncio
async def test_collect_project_metrics_scoped_to_project():
    client = FakeGraphClient()
    await client.upsert_node(
        Feature(node_type="Feature", project_slug="other", feature_slug="x", name="x")
    )

    metrics = await collect_project_metrics(client, "stagehand")

    assert metrics.total_nodes == 0
    assert metrics.node_counts_by_type == {}
