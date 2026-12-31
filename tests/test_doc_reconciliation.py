"""
Tests for modok.ingestion.doc_reconciliation (M3.2).
Written against FakeGraphClient — real address-keyed node/edge storage, not
AsyncMock call counts (see tests/fakes/graph_client.py and the M3.1 audit
finding it responds to).
"""

from __future__ import annotations

import pytest

from modok.ingestion.doc_reconciliation import (
    compute_content_hash,
    detect_deleted_docs,
    get_stored_content_hash,
    mark_doc_deleted,
    reconcile_described_by,
    reconcile_has_section,
)
from modok.quine.ids import idFrom
from modok.quine.models import Doc, DocSection, File

from tests.fakes.graph_client import FakeGraphClient


async def add_section_edge(
    client: FakeGraphClient, from_parts: tuple, edge_type: str, project: str, doc_path: str, heading_slug: str
) -> None:
    """Upsert a real DocSection node (so the fake's query-by-traversal can
    read its doc_path/heading_slug properties back) and wire an edge to it."""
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
    await client.write_edge_by_parts(
        from_parts, edge_type, ("doc-section", project, doc_path, heading_slug)
    )


# ---------------------------------------------------------------------------
# compute_content_hash / get_stored_content_hash — SI-RECON-001
# ---------------------------------------------------------------------------


# @spec SI-RECON-001
def test_compute_content_hash_is_deterministic():
    assert compute_content_hash("hello") == compute_content_hash("hello")


# @spec SI-RECON-001
def test_compute_content_hash_differs_for_different_content():
    assert compute_content_hash("hello") != compute_content_hash("goodbye")


# @spec SI-RECON-001
@pytest.mark.asyncio
async def test_get_stored_content_hash_returns_none_for_unwritten_node():
    client = FakeGraphClient()
    result = await get_stored_content_hash(client, ("file", "stagehand", "docs/x.md"))
    assert result is None


# @spec SI-RECON-001
@pytest.mark.asyncio
async def test_get_stored_content_hash_returns_stored_value():
    client = FakeGraphClient()
    await client.upsert_node(
        File(
            node_type="File",
            project_slug="stagehand",
            repo_path="docs/x.md",
            content_hash="abc123",
        )
    )
    result = await get_stored_content_hash(client, ("file", "stagehand", "docs/x.md"))
    assert result == "abc123"


# ---------------------------------------------------------------------------
# reconcile_described_by — SI-RECON-002
# ---------------------------------------------------------------------------


# @spec SI-RECON-002
@pytest.mark.asyncio
async def test_reconcile_described_by_removes_edge_for_renamed_heading():
    client = FakeGraphClient()
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "d.md", "old"
    )

    removed = await reconcile_described_by(client, "stagehand", "shtp", "d.md", ["new"])

    feature_id = idFrom("feature", "stagehand", "shtp")
    targets = [e for e in client.edges if e[0] == feature_id and e[1] == "DESCRIBED_BY"]
    assert removed == 1
    assert targets == [(feature_id, "DESCRIBED_BY", idFrom("doc-section", "stagehand", "d.md", "new"))]


# @spec SI-RECON-002
@pytest.mark.asyncio
async def test_reconcile_described_by_retains_other_docs_contribution():
    """The exact scenario the naive replace_edges_by_parts would get wrong:
    two docs (hld.md, lld.md) both describe the same Feature. Reconciling
    lld.md's headings must not disturb hld.md's edges."""
    client = FakeGraphClient()
    feature_id = idFrom("feature", "stagehand", "shtp")
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "hld.md", "overview"
    )
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "lld.md", "old-detail"
    )

    await reconcile_described_by(client, "stagehand", "shtp", "lld.md", ["new-detail"])

    targets = {e[2] for e in client.edges if e[0] == feature_id and e[1] == "DESCRIBED_BY"}
    assert targets == {
        idFrom("doc-section", "stagehand", "hld.md", "overview"),
        idFrom("doc-section", "stagehand", "lld.md", "new-detail"),
    }


# @spec SI-RECON-002
@pytest.mark.asyncio
async def test_reconcile_described_by_no_removal_when_headings_unchanged():
    client = FakeGraphClient()
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "d.md", "a"
    )

    removed = await reconcile_described_by(client, "stagehand", "shtp", "d.md", ["a"])

    assert removed == 0


# ---------------------------------------------------------------------------
# reconcile_has_section — SI-RECON-003
# ---------------------------------------------------------------------------


# @spec SI-RECON-003
@pytest.mark.asyncio
async def test_reconcile_has_section_removes_edge_for_removed_heading():
    client = FakeGraphClient()
    await add_section_edge(
        client, ("doc", "stagehand", "d.md"), "HAS_SECTION", "stagehand", "d.md", "gone"
    )

    removed = await reconcile_has_section(client, "stagehand", "d.md", [])

    doc_id = idFrom("doc", "stagehand", "d.md")
    assert removed == 1
    assert not any(e[0] == doc_id and e[1] == "HAS_SECTION" for e in client.edges)


# ---------------------------------------------------------------------------
# detect_deleted_docs — SI-RECON-004
# ---------------------------------------------------------------------------


# @spec SI-RECON-004
@pytest.mark.asyncio
async def test_detect_deleted_docs_finds_path_missing_from_discovery():
    client = FakeGraphClient()
    await client.upsert_node(
        DocSection(
            node_type="DocSection",
            project_slug="stagehand",
            doc_path="gone.md",
            heading_slug="x",
            heading_text="X",
            doc_type="lld",
        )
    )

    deleted = await detect_deleted_docs(client, "stagehand", discovered_doc_paths=set())

    assert deleted == ["gone.md"]


# @spec SI-RECON-004
@pytest.mark.asyncio
async def test_detect_deleted_docs_excludes_still_discovered_paths():
    client = FakeGraphClient()
    await client.upsert_node(
        DocSection(
            node_type="DocSection",
            project_slug="stagehand",
            doc_path="still-here.md",
            heading_slug="x",
            heading_text="X",
            doc_type="lld",
        )
    )

    deleted = await detect_deleted_docs(client, "stagehand", discovered_doc_paths={"still-here.md"})

    assert deleted == []


# @spec SI-RECON-004
@pytest.mark.asyncio
async def test_detect_deleted_docs_scoped_to_project():
    client = FakeGraphClient()
    await client.upsert_node(
        DocSection(
            node_type="DocSection",
            project_slug="other-project",
            doc_path="gone.md",
            heading_slug="x",
            heading_text="X",
            doc_type="lld",
        )
    )

    deleted = await detect_deleted_docs(client, "stagehand", discovered_doc_paths=set())

    assert deleted == []


# ---------------------------------------------------------------------------
# mark_doc_deleted — SI-RECON-005, SI-RECON-006
# ---------------------------------------------------------------------------


# @spec SI-RECON-005
@pytest.mark.asyncio
async def test_mark_doc_deleted_flips_status_on_file_node_without_deleting_it():
    client = FakeGraphClient()
    await client.upsert_node(
        File(node_type="File", project_slug="stagehand", repo_path="d.md", feature_slug="shtp")
    )

    await mark_doc_deleted(client, "stagehand", "d.md")

    file_id = idFrom("file", "stagehand", "d.md")
    assert file_id in client.nodes  # node itself is never deleted
    assert client.nodes[file_id]["status"] == "deleted"


# @spec SI-RECON-005
@pytest.mark.asyncio
async def test_mark_doc_deleted_flips_status_on_doc_node():
    client = FakeGraphClient()
    await client.upsert_node(
        Doc(node_type="Doc", project_slug="stagehand", doc_path="d.md", doc_type="unregistered")
    )

    await mark_doc_deleted(client, "stagehand", "d.md")

    doc_id = idFrom("doc", "stagehand", "d.md")
    assert client.nodes[doc_id]["status"] == "deleted"


# @spec SI-RECON-005
@pytest.mark.asyncio
async def test_mark_doc_deleted_reconciles_described_by_to_empty_without_touching_sibling_doc():
    client = FakeGraphClient()
    await client.upsert_node(
        File(node_type="File", project_slug="stagehand", repo_path="d.md", feature_slug="shtp")
    )
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "d.md", "a"
    )
    await add_section_edge(
        client, ("feature", "stagehand", "shtp"), "DESCRIBED_BY", "stagehand", "sibling.md", "b"
    )

    await mark_doc_deleted(client, "stagehand", "d.md")

    feature_id = idFrom("feature", "stagehand", "shtp")
    remaining = {e[2] for e in client.edges if e[0] == feature_id and e[1] == "DESCRIBED_BY"}
    assert remaining == {idFrom("doc-section", "stagehand", "sibling.md", "b")}


