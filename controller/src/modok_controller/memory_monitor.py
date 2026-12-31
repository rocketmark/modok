"""Memory-pressure monitoring across both MODOK planes and oMLX (M4.6).

Empirically confirmed during M4.1's design that `ps -o rss` on the oMLX
server process drastically undercounts its real footprint on Apple
Silicon -- MLX/Metal GPU-resident buffers for a loaded model are wired
unified memory the kernel does not attribute to a process's classic RSS
the way CPU-heap allocations are. A live test showed `ps` reporting
single-digit-MB RSS for a process that had just OOM'd the GPU loading a
~15GB model. System-wide `vm_stat` wired-page tracking is the reliable
signal here, not any one process's RSS -- this module uses both, but
only trusts `vm_stat` for "how much unified memory is actually in use."

@spec CTRL-MEM-001 through CTRL-MEM-005
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

_VM_STAT_LINE_RE = re.compile(r"^([\w \"]+?):\s+(\d+)\.?$", re.MULTILINE)
_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")


@dataclass(frozen=True)
class VMStatSnapshot:
    page_size_bytes: int
    free_bytes: int
    active_bytes: int
    inactive_bytes: int
    wired_bytes: int
    compressed_bytes: int
    swapins: int
    swapouts: int

    @property
    def used_bytes(self) -> int:
        # @spec CTRL-MEM-002
        return self.active_bytes + self.inactive_bytes + self.wired_bytes


@dataclass(frozen=True)
class ProcessMemory:
    """Best-effort ps -o rss reading. Labeled, not trusted, for a process
    whose real memory may be GPU-resident (see module docstring) -- report
    it, but never use it as the sole basis for a memory-pressure claim."""
    pid: int
    rss_bytes: int | None


@dataclass(frozen=True)
class MemorySnapshot:
    vm_stat: VMStatSnapshot
    quine_process: ProcessMemory | None  # diagnostic plane
    controller_process: ProcessMemory | None  # execution controller plane
    omlx_process: ProcessMemory | None  # unreliable RSS, see module docstring


def parse_vm_stat(raw: str) -> VMStatSnapshot:
    # @spec CTRL-MEM-001
    page_size_match = _PAGE_SIZE_RE.search(raw)
    page_size = int(page_size_match.group(1)) if page_size_match else 4096

    fields: dict[str, int] = {}
    for label, value in _VM_STAT_LINE_RE.findall(raw):
        fields[label.strip().strip('"')] = int(value)

    def pages(label: str) -> int:
        return fields.get(label, 0) * page_size

    return VMStatSnapshot(
        page_size_bytes=page_size,
        free_bytes=pages("Pages free"),
        active_bytes=pages("Pages active"),
        inactive_bytes=pages("Pages inactive"),
        wired_bytes=pages("Pages wired down"),
        compressed_bytes=pages("Pages occupied by compressor"),
        swapins=fields.get("Swapins", 0),
        swapouts=fields.get("Swapouts", 0),
    )


def read_vm_stat() -> VMStatSnapshot:
    proc = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=10)
    return parse_vm_stat(proc.stdout)


def _find_process_rss(match_substring: str) -> ProcessMemory | None:
    # @spec CTRL-MEM-003
    proc = subprocess.run(["ps", "-axo", "pid,rss,command"], capture_output=True, text=True, timeout=10)
    for line in proc.stdout.splitlines()[1:]:
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid_str, rss_str, command = parts
        if match_substring in command:
            return ProcessMemory(pid=int(pid_str), rss_bytes=int(rss_str) * 1024)
    return None


def find_quine_process() -> ProcessMemory | None:
    return _find_process_rss("quine.jar")


def find_omlx_process() -> ProcessMemory | None:
    return _find_process_rss("omlx-server")


def snapshot_memory(*, controller_pid: int | None = None) -> MemorySnapshot:
    # @spec CTRL-MEM-004, CTRL-MEM-005
    import os

    controller = None
    pid = controller_pid if controller_pid is not None else os.getpid()
    controller_rss = _read_self_rss(pid)
    if controller_rss is not None:
        controller = ProcessMemory(pid=pid, rss_bytes=controller_rss)

    return MemorySnapshot(
        vm_stat=read_vm_stat(),
        quine_process=find_quine_process(),
        controller_process=controller,
        omlx_process=find_omlx_process(),
    )


def _read_self_rss(pid: int) -> int | None:
    proc = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
    text = proc.stdout.strip()
    return int(text) * 1024 if text.isdigit() else None
