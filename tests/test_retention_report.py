"""
Tests for modok.ingestion.retention_report (M3.3).
Written against FakeGraphClient — real address-keyed node/edge storage.
"""

from __future__ import annotations

import pytest

from modok.ingestion.retention_report import find_orphaned_doc_sections
from modok.quine.models import Doc, DocSection, Feature

from tests.fakes.graph_client import FakeGraphClient


async def add_section(client: FakeGraphClient, project: str, doc_path: str, heading_slug: str) -> None:
    await client.upsert_node(
        DocSection(
            node_type="DocSection",
            project_slug=project,
            doc_path=doc_path,
            heading_slug=heading_slug,
            heading_text=heading_slug,
            doc_type="lld",
        )
    )


# @spec SI-RETAIN-001
@pytest.mark.asyncio
async def test_section_with_described_by_edge_is_not_orphaned():
    client = FakeGraphClient()
    await add_section(client, "stagehand", "d.md", "a")
    await client.upsert_node(
        Feature(node_type="Feature", project_slug="stagehand", feature_slug="shtp", name="shtp")
    )
    await client.write_edge_by_parts(
        ("feature", "stagehand", "shtp"), "DESCRIBED_BY", ("doc-section", "stagehand", "d.md", "a")
    )

    orphans = await find_orphaned_doc_sections(client, "stagehand")

    assert orphans == []


# @spec SI-RETAIN-001
@pytest.mark.asyncio
async def test_section_with_has_section_edge_is_not_orphaned():
    client = FakeGraphClient()
    await add_section(client, "stagehand", "d.md", "a")
    await client.upsert_node(
        Doc(node_type="Doc", project_slug="stagehand", doc_path="d.md", doc_type="unregistered")
    )
    await client.write_edge_by_parts(
        ("doc", "stagehand", "d.md"), "HAS_SECTION", ("doc-section", "stagehand", "d.md", "a")
    )

    orphans = await find_orphaned_doc_sections(client, "stagehand")

    assert orphans == []


# @spec SI-RETAIN-001
@pytest.mark.asyncio
async def test_section_with_no_incoming_edge_is_orphaned():
    client = FakeGraphClient()
    await add_section(client, "stagehand", "d.md", "renamed-away")

    orphans = await find_orphaned_doc_sections(client, "stagehand")

    assert len(orphans) == 1
    assert orphans[0].doc_path == "d.md"
    assert orphans[0].heading_slug == "renamed-away"


# @spec SI-RETAIN-002
@pytest.mark.asyncio
async def test_find_orphaned_doc_sections_does_not_modify_graph():
    client = FakeGraphClient()
    await add_section(client, "stagehand", "d.md", "renamed-away")
    nodes_before = dict(client.nodes)
    edges_before = set(client.edges)

    await find_orphaned_doc_sections(client, "stagehand")

    assert client.nodes == nodes_before
    assert client.edges == edges_before


# @spec SI-RETAIN-001
@pytest.mark.asyncio
async def test_orphan_detection_scoped_to_project():
    client = FakeGraphClient()
    await add_section(client, "other-project", "d.md", "a")

    orphans = await find_orphaned_doc_sections(client, "stagehand")

    assert orphans == []
