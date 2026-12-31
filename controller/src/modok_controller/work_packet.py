"""Versioned work packet, budgeter, deterministic packer, pointer-first
persistence (M3.5). See docs/llds/ctrl-work-packet.md.

Closes CTRL-PROP-017's residual gap: the first real persistence path for
bounded capability-era content outside Quine, with the bound enforced and
tested at the write path itself, not assumed from the packer's own
correctness.

@spec CTRL-WP-001 through CTRL-WP-009
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from modok_controller.context_compiler import CompiledContext, ContextReference

WORK_PACKET_SCHEMA_VERSION = 1
_RUN_STATE_PATH = Path("~/.modok/controller/run_state.db").expanduser()

_OPTIONAL_KINDS = frozenset({"maps", "laps"})


def estimate_tokens(text: str) -> int:
    """Deterministic ~4 characters/token heuristic. No model call, no
    network access -- same input always yields the same output."""
    return max(1, len(text) // 4) if text else 0


@dataclass(frozen=True)
class WorkPacket:
    schema_version: int
    packet_id: str
    run_id: str
    project_slug: str
    ticket_id: str
    pinned_commit: str
    objective: str
    acceptance_criteria: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    references: tuple[ContextReference, ...]
    spec_references: tuple[str, ...]
    tool_names: tuple[str, ...]
    output_schema: str
    verification_commands: tuple[str, ...]
    token_estimate: int
    created_at: str


class WorkPacketTooLargeError(Exception):
    """Raised when required evidence cannot fit within the token budget
    even after dropping every optional reference, or when even the
    packet's fixed fields alone exceed the budget. The packer fails
    loudly rather than silently dropping required evidence; splitting
    into multiple packets is not built in this milestone."""


def _reference_tokens(ref: ContextReference) -> int:
    return estimate_tokens(ref.excerpt or "")


def _fixed_overhead_tokens(
    objective: str,
    acceptance_criteria: tuple[str, ...],
    allowed_paths: tuple[str, ...],
    spec_references: tuple[str, ...],
    tool_names: tuple[str, ...],
    output_schema: str,
    verification_commands: tuple[str, ...],
) -> int:
    rendered = "\n".join(
        [
            objective,
            *acceptance_criteria,
            *allowed_paths,
            *spec_references,
            *tool_names,
            output_schema,
            *verification_commands,
        ]
    )
    return estimate_tokens(rendered)


def pack_work_packet(
    compiled: CompiledContext,
    *,
    run_id: str,
    objective: str,
    acceptance_criteria: tuple[str, ...],
    allowed_paths: tuple[str, ...],
    spec_references: tuple[str, ...],
    tool_names: tuple[str, ...],
    output_schema: str,
    verification_commands: tuple[str, ...],
    token_budget: int,
    reserved_output_tokens: int,
) -> WorkPacket:
    fixed_tokens = _fixed_overhead_tokens(
        objective,
        acceptance_criteria,
        allowed_paths,
        spec_references,
        tool_names,
        output_schema,
        verification_commands,
    )
    available = token_budget - reserved_output_tokens - fixed_tokens
    if available < 0:
        raise WorkPacketTooLargeError(
            f"fixed packet fields alone cost {fixed_tokens} tokens, exceeding the "
            f"{token_budget - reserved_output_tokens} tokens available after reserving "
            f"{reserved_output_tokens} for output"
        )

    required = [r for r in compiled.references if r.kind not in _OPTIONAL_KINDS]
    optional = [r for r in compiled.references if r.kind in _OPTIONAL_KINDS]

    included: list[ContextReference] = []
    used = 0
    for ref in required:
        cost = _reference_tokens(ref)
        if used + cost > available:
            raise WorkPacketTooLargeError(
                f"required reference {ref.path!r} ({cost} tokens) does not fit in the "
                f"remaining budget ({available - used} tokens left)"
            )
        included.append(ref)
        used += cost

    for ref in optional:
        cost = _reference_tokens(ref)
        if used + cost > available:
            continue
        included.append(ref)
        used += cost

    return WorkPacket(
        schema_version=WORK_PACKET_SCHEMA_VERSION,
        packet_id=f"{run_id}-{len(included)}-{used}",
        run_id=run_id,
        project_slug=compiled.project_slug,
        ticket_id=compiled.ticket_id,
        pinned_commit=compiled.pinned_commit,
        objective=objective,
        acceptance_criteria=tuple(acceptance_criteria),
        allowed_paths=tuple(allowed_paths),
        references=tuple(included),
        spec_references=tuple(spec_references),
        tool_names=tuple(tool_names),
        output_schema=output_schema,
        verification_commands=tuple(verification_commands),
        token_estimate=fixed_tokens + used,
        created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _connect(path: Path | None) -> sqlite3.Connection:
    db_path = path if path is not None else _RUN_STATE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS work_packets (
            packet_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            payload TEXT NOT NULL,
            byte_size INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    return conn


def _serialize(packet: WorkPacket) -> str:
    return json.dumps(asdict(packet))


def save_work_packet(packet: WorkPacket, *, max_bytes: int, path: Path | None = None) -> None:
    payload = _serialize(packet)
    byte_size = len(payload.encode("utf-8"))
    if byte_size > max_bytes:
        raise WorkPacketTooLargeError(
            f"serialized work packet {packet.packet_id!r} is {byte_size} bytes, "
            f"exceeding the {max_bytes}-byte persistence ceiling"
        )

    conn = _connect(path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO work_packets "
            "(packet_id, run_id, schema_version, payload, byte_size, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (packet.packet_id, packet.run_id, packet.schema_version, payload, byte_size, packet.created_at),
        )
        conn.commit()
    finally:
        conn.close()


def load_work_packet(packet_id: str, *, path: Path | None = None) -> WorkPacket | None:
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT payload FROM work_packets WHERE packet_id = ?", (packet_id,)
        ).fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        data["acceptance_criteria"] = tuple(data["acceptance_criteria"])
        data["allowed_paths"] = tuple(data["allowed_paths"])
        data["spec_references"] = tuple(data["spec_references"])
        data["tool_names"] = tuple(data["tool_names"])
        data["verification_commands"] = tuple(data["verification_commands"])
        data["references"] = tuple(ContextReference(**r) for r in data["references"])
        return WorkPacket(**data)
    finally:
        conn.close()
