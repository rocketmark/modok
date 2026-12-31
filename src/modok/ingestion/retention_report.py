"""Read-only retention/orphan reporting (M3.3).

Reporting only. No pruning, no deletion, no destructive migration is
implemented in this milestone -- "graph cleanup starts non-destructive"
(standing M3 constraint). See docs/llds/ingestion-pipeline.md § Retention
Reporting (M3.3) for the reconstructable-vs-historical-evidence boundary
this module deliberately stays inside. @spec SI-RETAIN-001 through
SI-RETAIN-003.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OrphanedSection:
    doc_path: str
    heading_slug: str
    heading_text: str


# @spec SI-RETAIN-001, SI-RETAIN-002
async def find_orphaned_doc_sections(client: Any, project_slug: str) -> list[OrphanedSection]:
    """A DocSection with no incoming DESCRIBED_BY (from any Feature) and no
    incoming HAS_SECTION (from any Doc) edge is orphaned: its heading was
    renamed, removed, or its document was deleted, and M3.2's reconciliation
    already dropped the edge -- but the node itself was deliberately never
    deleted. This function only reports that set; it prunes nothing."""
    all_sections = await client.query(
        "MATCH (s) WHERE s.node_type = 'DocSection' AND s.project_slug = $p "
        "RETURN s.doc_path AS doc_path, s.heading_slug AS heading_slug, "
        "s.heading_text AS heading_text",
        {"p": project_slug},
    )
    described_by_targets = await client.query(
        "MATCH (f)-[:DESCRIBED_BY]->(s) WHERE f.project_slug = $p "
        "RETURN s.doc_path AS doc_path, s.heading_slug AS heading_slug",
        {"p": project_slug},
    )
    has_section_targets = await client.query(
        "MATCH (d)-[:HAS_SECTION]->(s) WHERE d.project_slug = $p "
        "RETURN s.doc_path AS doc_path, s.heading_slug AS heading_slug",
        {"p": project_slug},
    )
    referenced = {(r[0], r[1]) for r in described_by_targets} | {
        (r[0], r[1]) for r in has_section_targets
    }

    return [
        OrphanedSection(doc_path=row[0], heading_slug=row[1], heading_text=row[2])
        for row in all_sections
        if (row[0], row[1]) not in referenced
    ]
