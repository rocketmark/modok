"""Incremental reconciliation for the ingestion pipeline (M3.2).

See docs/llds/ingestion-pipeline.md § Incremental Reconciliation and
Deleted-Document Detection (M3.2) for the design rationale. @spec SI-RECON-001
through SI-RECON-006.
"""

from __future__ import annotations

import hashlib
from typing import Any


def compute_content_hash(content: str) -> str:
    """SHA-256 hex digest of a doc's raw content, used for unchanged-doc
    skip detection. @spec SI-RECON-001"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# @spec SI-RECON-001
async def get_stored_content_hash(client: Any, node_parts: tuple[str, ...]) -> str | None:
    """Read back the content_hash stored on whatever node currently
    represents this doc (File for a registered doc, Doc for an unregistered
    one), addressed by its idFrom() parts. Returns None both when the node
    has never been written and when it exists but carries no hash yet --
    either way, 'cannot claim unchanged', never a risky default."""
    args = ", ".join(f"$p{i}" for i in range(len(node_parts)))
    params = {f"p{i}": p for i, p in enumerate(node_parts)}
    rows = await client.query(
        f"MATCH (n) WHERE id(n) = idFrom({args}) RETURN n.content_hash AS h", params
    )
    if not rows or rows[0][0] is None:
        return None
    return rows[0][0]


# @spec SI-RECON-002
async def reconcile_described_by(
    client: Any,
    project_slug: str,
    feature_slug: str,
    doc_path: str,
    current_heading_slugs: list[str],
) -> int:
    """Rebuild a Feature's DESCRIBED_BY edges so they reflect exactly this
    doc's current headings, without disturbing DESCRIBED_BY edges any other
    doc contributes to the same Feature. Reads the Feature's complete
    current target set, retains every entry whose doc_path differs from
    this one, and passes retained + this-doc's-current-headings to
    replace_edges_by_parts -- which deletes everything from the source
    first and recreates only the given list, so there is no duplication
    risk and no other doc's contribution is touched. Returns the number of
    this doc's edges removed (headings no longer present)."""
    rows = await client.query(
        "MATCH (f)-[:DESCRIBED_BY]->(s) WHERE id(f) = idFrom('feature', $p, $feat) "
        "RETURN s.doc_path AS doc_path, s.heading_slug AS heading_slug",
        {"p": project_slug, "feat": feature_slug},
    )
    retained = [(dp, hs) for dp, hs in rows if dp != doc_path]
    removed = sum(1 for dp, hs in rows if dp == doc_path and hs not in current_heading_slugs)
    target = retained + [(doc_path, hs) for hs in current_heading_slugs]
    await client.replace_edges_by_parts(
        ("feature", project_slug, feature_slug),
        "DESCRIBED_BY",
        [("doc-section", project_slug, dp, hs) for dp, hs in target],
    )
    return removed


# @spec SI-RECON-003
async def reconcile_has_section(
    client: Any,
    project_slug: str,
    doc_path: str,
    current_heading_slugs: list[str],
) -> int:
    """Same idea as reconcile_described_by for the unregistered-doc path's
    Doc-[:HAS_SECTION]->DocSection edges. The source node (Doc) is already
    uniquely keyed by doc_path, so there is no cross-doc retention step --
    the full target list for this call IS this doc's current heading set."""
    rows = await client.query(
        "MATCH (d)-[:HAS_SECTION]->(s) WHERE id(d) = idFrom('doc', $p, $dp) "
        "RETURN s.heading_slug AS heading_slug",
        {"p": project_slug, "dp": doc_path},
    )
    existing_slugs = [r[0] for r in rows]
    removed = sum(1 for hs in existing_slugs if hs not in current_heading_slugs)
    await client.replace_edges_by_parts(
        ("doc", project_slug, doc_path),
        "HAS_SECTION",
        [("doc-section", project_slug, doc_path, hs) for hs in current_heading_slugs],
    )
    return removed


# @spec SI-RECON-004
async def detect_deleted_docs(
    client: Any, project_slug: str, discovered_doc_paths: set[str]
) -> list[str]:
    """Full discovery-set diff: every doc_path Quine currently has
    DocSection evidence for, that this run's discovery pass did not find,
    is a deleted or renamed-away document. Mirrors
    modok.ingestion.github.reconcile_deleted_tickets's full-unfiltered-sweep
    discipline -- the only way to positively confirm absence."""
    rows = await client.query(
        "MATCH (s) WHERE s.node_type = 'DocSection' AND s.project_slug = $p "
        "RETURN DISTINCT s.doc_path AS doc_path",
        {"p": project_slug},
    )
    known_paths = {r[0] for r in rows if r[0] is not None}
    return sorted(known_paths - discovered_doc_paths)


# @spec SI-RECON-005, SI-RECON-006
async def mark_doc_deleted(client: Any, project_slug: str, doc_path: str) -> None:
    """Flip status="deleted" on whatever node represents this doc (File for
    a registered doc, Doc for an unregistered one) -- mirroring
    CustomerIssue/RootCauseEscalation's status-flip precedent, never a node
    delete -- and reconcile its DocSection edges down to the empty set.
    A File node reached only via modules/source_files/test_files (no
    matching DocSection.doc_path) is never targeted, since the only way
    this function is invoked is via a doc_path detect_deleted_docs found
    through DocSection evidence (SI-RECON-006). The owning Feature (if any)
    is read directly off the File/Doc node's own feature_slug property --
    no graph traversal needed -- so DESCRIBED_BY is only reconciled when
    this was in fact a registered doc."""
    file_rows = await client.query(
        "MATCH (n) WHERE id(n) = idFrom('file', $p, $dp) RETURN n.feature_slug AS feature_slug",
        {"p": project_slug, "dp": doc_path},
    )
    doc_rows = await client.query(
        "MATCH (n) WHERE id(n) = idFrom('doc', $p, $dp) RETURN n.feature_slug AS feature_slug",
        {"p": project_slug, "dp": doc_path},
    )
    feature_slug = (file_rows[0][0] if file_rows else None) or (
        doc_rows[0][0] if doc_rows else None
    )

    await client.query(
        "MATCH (n) WHERE id(n) = idFrom('file', $p, $dp) AND n.node_type = 'File' "
        "SET n.status = 'deleted'",
        {"p": project_slug, "dp": doc_path},
    )
    await client.query(
        "MATCH (n) WHERE id(n) = idFrom('doc', $p, $dp) AND n.node_type = 'Doc' "
        "SET n.status = 'deleted'",
        {"p": project_slug, "dp": doc_path},
    )

    if feature_slug:
        await reconcile_described_by(client, project_slug, feature_slug, doc_path, [])
    await reconcile_has_section(client, project_slug, doc_path, [])
