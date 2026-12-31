"""Context Compiler -- LID-first selection & retrieval ladder (M3.4 + M3.6).

See docs/llds/ctrl-context-compiler.md for the design rationale. One
function, compile_context, implements the ladder described there: known
anchors (quine_retrieve) -> LID registry (lid_recall) -> graph neighbors
(already present in rungs 1-2's results, no separate call) -> bounded text
search (fallback only). Rung 5 (targeted model interpretation) is not built
in this milestone -- CompiledContext.model_interpretation_used is always
False.

@spec CTRL-CTX-001 through CTRL-CTX-014
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from modok_controller.capabilities.read_only import lid_recall, quine_retrieve, read_file, text_search
from modok_controller.capability import CapabilityResult

_MAPS_LAPS_PATTERN = r"(?i)(property-register|proof-obligation|\bMAPS\b|\bLAPS\b)"


@dataclass(frozen=True)
class ContextReference:
    kind: str  # "hld" | "lld" | "spec" | "code" | "test" | "maps" | "laps"
    path: str
    status: str  # "resolved" | "stale" | "unresolved"
    excerpt: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CompiledContext:
    project_slug: str
    ticket_id: str
    pinned_commit: str
    affected_features: tuple[str, ...]
    references: tuple[ContextReference, ...]
    model_interpretation_used: bool = False
    # M4.2: the issue's own summary text, surfaced here (not re-fetched by
    # a caller) because rung 1's quine_retrieve call already returns it --
    # a worker-adapter prompt needs it as the task objective.
    issue_summary: str = ""


class ContextCompilationError(Exception):
    """Raised only when the top-level anchor lookup itself fails (e.g. the
    ticket doesn't exist) -- never for an individual stale/unresolved
    reference, which is recorded in the result instead."""


_DOC_TYPE_TO_KIND = {"hld": "hld", "lld": "lld", "spec": "spec"}


def _current_head_sha(repo_path: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"], capture_output=True, text=True
    )
    return proc.stdout.strip()


def _resolve_reference(
    kind: str,
    path: str,
    repo_path: Path,
    read_file_fn: Callable[..., CapabilityResult],
    *,
    line_start: int | None = None,
    line_end: int | None = None,
) -> ContextReference:
    result = read_file_fn(repo_path, path)
    if result.status != "ok":
        return ContextReference(
            kind=kind, path=path, status="stale", reason=result.error_message or "read failed"
        )
    content = result.stdout_excerpt
    if line_start is None:
        return ContextReference(kind=kind, path=path, status="resolved", excerpt=content)

    lines = content.splitlines()
    end = line_end if line_end is not None else line_start
    if line_start < 1 or end > len(lines):
        return ContextReference(
            kind=kind,
            path=path,
            status="stale",
            line_start=line_start,
            line_end=line_end,
            reason=f"recorded line range {line_start}-{end} no longer within "
            f"the file's current {len(lines)} lines",
        )
    excerpt = "\n".join(lines[line_start - 1 : end])
    return ContextReference(
        kind=kind, path=path, status="resolved", excerpt=excerpt, line_start=line_start, line_end=end
    )


def _node_props(node: dict) -> dict:
    return node.get("properties", {}) if isinstance(node, dict) else {}


def compile_context(
    project_slug: str,
    ticket_id: str,
    repo_path: Path,
    *,
    quine_retrieve_fn: Callable[[str, str], CapabilityResult] = quine_retrieve,
    lid_recall_fn: Callable[..., CapabilityResult] = lid_recall,
    read_file_fn: Callable[..., CapabilityResult] = read_file,
    text_search_fn: Callable[..., CapabilityResult] = text_search,
) -> CompiledContext:
    pinned_commit = _current_head_sha(repo_path)

    # Rung 1: known anchors.
    anchor_result = quine_retrieve_fn(project_slug, ticket_id)
    if anchor_result.status != "ok":
        raise ContextCompilationError(
            f"anchor lookup failed for {project_slug}/{ticket_id}: {anchor_result.error_message}"
        )
    packet = anchor_result.data or {}
    issue_summary = (packet.get("issue") or {}).get("summary", "")
    affected_areas = packet.get("affected_areas", [])
    affected_features = tuple(
        a["id"].split(":", 1)[1] for a in affected_areas if a.get("type") == "feature"
    )

    seen_paths: set[str] = set()
    references: list[ContextReference] = []

    def add_whole_file(kind: str, path: str) -> None:
        if path in seen_paths:
            return
        seen_paths.add(path)
        references.append(_resolve_reference(kind, path, repo_path, read_file_fn))

    # Rung 3 data (graph neighbors) is already present in rung 1's packet --
    # no separate traversal call (CTRL-CTX-003).
    for path in packet.get("relevant_files", []):
        add_whole_file("code", path)
    for path in packet.get("relevant_tests", []):
        add_whole_file("test", path)

    # Rung 2: LID registry, per affected feature/module.
    for area in affected_areas:
        area_type = area.get("type")
        area_id = area.get("id", "")
        slug = area_id.split(":", 1)[1] if ":" in area_id else area_id
        if area_type == "feature":
            recall_result = lid_recall_fn(project_slug, feature_slug=slug)
        elif area_type == "module":
            recall_result = lid_recall_fn(project_slug, module_slug=slug)
        else:
            continue

        if recall_result.status != "ok":
            references.append(
                ContextReference(
                    kind="lld",
                    path=f"<{area_type}:{slug}>",
                    status="unresolved",
                    reason=recall_result.error_message or "lid_recall failed",
                )
            )
            continue

        for node in (recall_result.data or {}).get("nodes", []):
            props = _node_props(node)
            node_type = props.get("node_type")
            if node_type == "DocSection":
                kind = _DOC_TYPE_TO_KIND.get(props.get("doc_type", ""), "lld")
                path = props.get("doc_path")
                if path is None or path in seen_paths:
                    continue
                seen_paths.add(path)
                references.append(
                    _resolve_reference(
                        kind,
                        path,
                        repo_path,
                        read_file_fn,
                        line_start=props.get("line_start"),
                        line_end=props.get("line_end"),
                    )
                )
            elif node_type == "File":
                add_whole_file("code", props.get("repo_path", ""))
            elif node_type == "TestFile":
                add_whole_file("test", props.get("repo_path", ""))
            # Feature/Module nodes themselves are structural, not textual
            # references -- skipped.

    # Best-effort MAPS/LAPS references near the feature's own paths (CTRL-CTX-013).
    maps_laps_result = text_search_fn(repo_path, _MAPS_LAPS_PATTERN, max_results=10)
    if maps_laps_result.status == "ok":
        for match in (maps_laps_result.data or {}).get("matches", []):
            path = match.get("path", "")
            if path in seen_paths:
                continue
            seen_paths.add(path)
            kind = "laps" if "proof" in path.lower() else "maps"
            references.append(
                ContextReference(kind=kind, path=path, status="resolved", excerpt=match.get("text"))
            )

    return CompiledContext(
        project_slug=project_slug,
        ticket_id=ticket_id,
        pinned_commit=pinned_commit,
        affected_features=affected_features,
        references=tuple(references),
        issue_summary=issue_summary,
        model_interpretation_used=False,
    )


def request_followup_context(
    compiled: CompiledContext,
    path: str,
    repo_path: Path,
    *,
    read_file_fn: Callable[..., CapabilityResult] = read_file,
) -> ContextReference:
    """Resolve exactly one additional path, with the same stale/unresolved
    marking as compile_context -- never re-runs the ladder."""
    return _resolve_reference("code", path, repo_path, read_file_fn)
