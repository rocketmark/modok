"""FakeGraphClient — a minimal in-memory QuineClient stand-in with real,
address-keyed node/edge storage.

M3.1's audit found that the existing SI-WRITE-002/003 idempotency tests only
asserted `AsyncMock` call counts, never actual graph state. This fake exists
so M3.2's reconciliation tests (and the SI-WRITE/SI-UNREG tests upgraded
alongside them) can assert real post-write graph state — no duplicate nodes,
no duplicate edges, correct survivors after a scoped removal — instead of
counting calls.

Deliberately NOT a general Cypher interpreter: `query()` recognizes only the
small, fixed set of query shapes production code in `modok.ingestion`
actually emits (see each branch below). An unrecognized query raises
`NotImplementedError` rather than silently returning nothing, so a new query
shape in production code fails the test loudly instead of passing by
accident.
"""

from __future__ import annotations

import re
from typing import Any

from modok.quine.ids import idFrom
from modok.quine.models import Doc, DocSection, Feature, File, Module, QuineNode, TestFile

_IDFROM_RE = re.compile(r"idFrom\(([^)]*)\)")


def _resolve_idfrom(cypher: str, params: dict[str, Any]) -> int:
    """Parse the literal/`$param` argument list of the first idFrom(...) call
    in a query string and compute the same address a real `idFrom()` call
    embedded in Cypher would resolve to."""
    match = _IDFROM_RE.search(cypher)
    if not match:
        raise ValueError(f"No idFrom(...) found in query: {cypher}")
    parts: list[str] = []
    for raw_arg in match.group(1).split(","):
        arg = raw_arg.strip()
        if arg.startswith("'") and arg.endswith("'"):
            parts.append(arg[1:-1])
        elif arg.startswith("$"):
            parts.append(params[arg[1:]])
        else:
            raise ValueError(f"Unrecognized idFrom() argument: {arg!r} in query: {cypher}")
    return idFrom(*parts)


def _node_id_from_model(node: QuineNode) -> int:
    if isinstance(node, Feature):
        return idFrom("feature", node.project_slug, node.feature_slug)
    if isinstance(node, Module):
        return idFrom("module", node.project_slug, node.module_slug)
    if isinstance(node, File):
        return idFrom("file", node.project_slug, node.repo_path)
    if isinstance(node, TestFile):
        return idFrom("test-file", node.project_slug, node.repo_path)
    if isinstance(node, Doc):
        return idFrom("doc", node.project_slug, node.doc_path)
    if isinstance(node, DocSection):
        return idFrom("doc-section", node.project_slug, node.doc_path, node.heading_slug)
    raise ValueError(f"FakeGraphClient has no address scheme for {type(node).__name__}")


class FakeGraphClient:
    def __init__(self) -> None:
        self.nodes: dict[int, dict[str, Any]] = {}
        self.edges: set[tuple[int, str, int]] = set()
        self.upsert_calls = 0
        self.replace_edges_by_parts_calls = 0

    # ------------------------------------------------------------------
    # Node / edge writes — real production surface
    # ------------------------------------------------------------------

    async def upsert_node(self, node: QuineNode) -> None:
        self.upsert_calls += 1
        self.nodes[_node_id_from_model(node)] = node.model_dump()

    async def write_edge_by_parts(
        self, from_parts: tuple[str, ...], edge_type: str, to_parts: tuple[str, ...]
    ) -> None:
        self.edges.add((idFrom(*from_parts), edge_type, idFrom(*to_parts)))

    async def replace_edges_by_parts(
        self,
        from_parts: tuple[str, ...],
        edge_type: str,
        to_parts_list: list[tuple[str, ...]],
    ) -> None:
        self.replace_edges_by_parts_calls += 1
        from_id = idFrom(*from_parts)
        self.edges = {e for e in self.edges if not (e[0] == from_id and e[1] == edge_type)}
        for to_parts in to_parts_list:
            await self.write_edge_by_parts(from_parts, edge_type, to_parts)

    async def node_exists_by_parts(self, parts: tuple[str, ...]) -> bool:
        return idFrom(*parts) in self.nodes

    # ------------------------------------------------------------------
    # Raw query — recognizes a fixed set of shapes only
    # ------------------------------------------------------------------

    async def query(self, cypher: str, params: dict[str, Any] | None = None) -> list[list[Any]]:
        params = params or {}

        node_count_match = re.match(
            r"MATCH \((\w+)\) WHERE \1\.project_slug = \$(\w+) "
            r"RETURN \1\.node_type AS \w+, count\(\1\) AS \w+",
            cypher,
        )
        if node_count_match:
            # M3.7 metrics: node counts by type, scoped to one project.
            var, param_name = node_count_match.groups()
            project = params[param_name]
            counts: dict[str, int] = {}
            for props in self.nodes.values():
                if props.get("project_slug") == project:
                    counts[props.get("node_type")] = counts.get(props.get("node_type"), 0) + 1
            return sorted(([t, c] for t, c in counts.items()), key=lambda row: row[0])

        edge_count_match = re.match(
            r"MATCH \((\w+)\)-\[(\w+)\]->\(\) WHERE \1\.project_slug = \$(\w+) "
            r"RETURN type\(\2\) AS \w+, count\(\2\) AS \w+",
            cypher,
        )
        if edge_count_match:
            # M3.7 metrics: edge counts by type, scoped to sources in one project.
            _src_var, _edge_var, param_name = edge_count_match.groups()
            project = params[param_name]
            counts: dict[str, int] = {}
            for f, et, _t in self.edges:
                if self.nodes.get(f, {}).get("project_slug") == project:
                    counts[et] = counts.get(et, 0) + 1
            return sorted(([t, c] for t, c in counts.items()), key=lambda row: row[0])

        if "RETURN DISTINCT" in cypher:
            # detect_deleted_docs: full project-scoped scan for a property.
            field_match = re.search(r"RETURN DISTINCT \w+\.(\w+)", cypher)
            assert field_match
            field = field_match.group(1)
            type_match = re.search(r"node_type\s*=\s*'(\w+)'", cypher)
            node_type = type_match.group(1) if type_match else None
            project = params.get("p")
            values = {
                props.get(field)
                for props in self.nodes.values()
                if (node_type is None or props.get("node_type") == node_type)
                and props.get("project_slug") == project
            }
            return [[v] for v in values]

        node_scan_match = re.match(
            r"MATCH \((\w+)\) WHERE \1\.node_type = '(\w+)' AND \1\.project_slug = \$(\w+) "
            r"RETURN (.+)$",
            cypher,
        )
        if node_scan_match:
            # M3.3 retention report: full project-scoped node scan,
            # projecting several fields per row (not DISTINCT-collapsed).
            var, node_type, param_name, return_clause = node_scan_match.groups()
            project = params[param_name]
            fields = [
                m.group(1) for m in re.finditer(rf"\b{var}\.(\w+)\s+AS\s+\w+", return_clause)
            ]
            rows = []
            for props in self.nodes.values():
                if props.get("node_type") == node_type and props.get("project_slug") == project:
                    rows.append([props.get(f) for f in fields])
            return rows

        prop_traversal_match = re.match(
            r"MATCH \((\w+)\)-\[:(\w+)\]->\((\w+)\) WHERE \1\.project_slug = \$(\w+) "
            r"RETURN (.+)$",
            cypher,
        )
        if prop_traversal_match:
            # M3.3 retention report: enumerate every edge of a type whose
            # SOURCE matches a property filter (not an id lookup), covering
            # all sources at once rather than one Feature/Doc at a time.
            src_var, edge_type, tgt_var, param_name, return_clause = prop_traversal_match.groups()
            project = params[param_name]
            fields = [
                m.group(1) for m in re.finditer(rf"\b{tgt_var}\.(\w+)\s+AS\s+\w+", return_clause)
            ]
            rows = []
            for f, et, t in self.edges:
                if et != edge_type:
                    continue
                if self.nodes.get(f, {}).get("project_slug") != project:
                    continue
                tgt_props = self.nodes.get(t, {})
                rows.append([tgt_props.get(field) for field in fields])
            return rows

        if re.search(r"SET\s+n\.status\s*=", cypher):
            node_id = _resolve_idfrom(cypher, params)
            type_match = re.search(r"node_type\s*=\s*'(\w+)'", cypher)
            if node_id in self.nodes:
                if type_match and self.nodes[node_id].get("node_type") != type_match.group(1):
                    return []
                status_match = re.search(r"n\.status\s*=\s*'(\w+)'", cypher)
                assert status_match
                self.nodes[node_id]["status"] = status_match.group(1)
            return []

        delete_incoming_match = re.match(
            r"MATCH \(\)-\[r:(\w+)\]->\(\w+\) WHERE id\(\w+\) = idFrom\(.*\) DELETE r", cypher
        )
        if delete_incoming_match:
            # Pre-existing stale-edge cleanup in _write_nodes_and_edges
            # (test_files path): delete every edge of this type whose
            # TARGET is the resolved address, regardless of source.
            edge_type = delete_incoming_match.group(1)
            target_id = _resolve_idfrom(cypher, params)
            self.edges = {
                e for e in self.edges if not (e[1] == edge_type and e[2] == target_id)
            }
            return []

        scalar_match = re.match(r"MATCH \(n\) WHERE id\(n\) = idFrom\(.*\) RETURN n\.(\w+)", cypher)
        if scalar_match:
            node_id = _resolve_idfrom(cypher, params)
            return [[self.nodes.get(node_id, {}).get(scalar_match.group(1))]]

        return_match = re.search(r"RETURN (.+)$", cypher)
        edge_type_match = re.search(r"-\[:?(\w+)\]->", cypher)
        if return_match and edge_type_match and "DISTINCT" not in cypher:
            # reconcile_described_by / reconcile_has_section: enumerate a
            # source node's current out-edges of one type, projecting target
            # properties named in the RETURN clause (in order, "AS alias").
            from_id = _resolve_idfrom(cypher, params)
            edge_type = edge_type_match.group(1)
            fields = [
                m.group(1) for m in re.finditer(r"\bs\.(\w+)\s+AS\s+\w+", return_match.group(1))
            ]
            rows = []
            for f, et, t in self.edges:
                if f == from_id and et == edge_type:
                    props = self.nodes.get(t, {})
                    rows.append([props.get(field) for field in fields])
            return rows

        raise NotImplementedError(f"FakeGraphClient.query: unrecognized pattern: {cypher}")
