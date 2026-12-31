"""Tests for modok_controller.memory_monitor (M4.6). parse_vm_stat is
tested against a captured, real vm_stat sample (deterministic); the
process-lookup functions are exercised live by test_benchmark.py's own
real-machine assertions, not re-mocked here."""

from __future__ import annotations

from modok_controller.memory_monitor import parse_vm_stat

SAMPLE_VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     6238.
Pages active:                                 118803.
Pages inactive:                               117050.
Pages speculative:                                74.
Pages throttled:                                   0.
Pages wired down:                             919365.
Pages purgeable:                                   2.
"Translation faults":                     4906370307.
Pages copy-on-write:                        99213284.
Pages zero filled:                        3164006776.
Pages reactivated:                         883992806.
Pages purged:                               71041460.
File-backed pages:                             86253.
Anonymous pages:                              149674.
Pages stored in compressor:                   483600.
Pages occupied by compressor:                 358783.
Decompressions:                            737440740.
Compressions:                              816153024.
Pageins:                                   147840481.
Pageouts:                                     130962.
Swapins:                                    13376759.
Swapouts:                                   16976277.
"""


# @spec CTRL-MEM-001
def test_parse_vm_stat_reads_page_size():
    snap = parse_vm_stat(SAMPLE_VM_STAT)
    assert snap.page_size_bytes == 16384


# @spec CTRL-MEM-001
def test_parse_vm_stat_converts_pages_to_bytes():
    snap = parse_vm_stat(SAMPLE_VM_STAT)
    assert snap.free_bytes == 6238 * 16384
    assert snap.wired_bytes == 919365 * 16384


# @spec CTRL-MEM-002
def test_used_bytes_is_active_plus_inactive_plus_wired():
    snap = parse_vm_stat(SAMPLE_VM_STAT)
    assert snap.used_bytes == snap.active_bytes + snap.inactive_bytes + snap.wired_bytes


# @spec CTRL-MEM-001
def test_parse_vm_stat_reads_swap_counts():
    snap = parse_vm_stat(SAMPLE_VM_STAT)
    assert snap.swapins == 13376759
    assert snap.swapouts == 16976277


# @spec CTRL-MEM-001
def test_parse_vm_stat_does_not_confuse_quoted_label_with_a_tracked_field():
    """"Translation faults": is a label containing literal quote
    characters -- confirms the parser doesn't choke on it or misattribute
    its value to a tracked field."""
    snap = parse_vm_stat(SAMPLE_VM_STAT)
    assert snap.wired_bytes == 919365 * 16384  # unaffected by the quoted line
