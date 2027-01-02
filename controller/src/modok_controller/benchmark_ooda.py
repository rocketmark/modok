"""M4F.0/M4F.3: shared verified-completion scoring for the three-arm
comparative benchmark. See docs/llds/ctrl-ooda-benchmark.md.

Deliberately narrow for this session: only the scoring function common
to all three arms is implemented and tested here. Arm A's own packet
construction (an "ordinary exploration" worker given the full worktree
as its writable scope, rather than a curated allowed_paths list) raises
a real design question this module does not resolve -- today's
allowed_paths (patch_proposal.py's own disallowed-paths check) is a
finite, enumerated tuple of specific paths; there is no existing
wildcard/whole-repo sentinel, and adding one touches the same
authorization-critical check CTRL-PROP-012 already covers. That is a
real design decision deserving its own focused review, not a change
folded in at the tail end of this milestone's implementation pass --
recorded here, not silently worked around. The actual three-arm corpus
run (real baseline numbers, Arm A's construction, pinned-condition
assertions, the corpus manifest) remains explicitly deferred to live
verification, per this milestone's own phase gate.

@spec CTRL-BENCH-004
"""

from __future__ import annotations

from modok_controller.failure_analysis import MalformedJunitReportError, parse_junit_outcome


def score_verified_completion(junit_report: str, target_node_id: str) -> bool:
    """The one metric this milestone commits to being identical across
    all three benchmark arms (CTRL-PROP-036): True only when
    parse_junit_outcome positively confirms target_node_id passed in
    this attempt's own report -- never inferred from a blanket suite-
    level pass, and never from the node id's mere absence from a
    failure list. A malformed report is never scored as a completion."""
    try:
        return parse_junit_outcome(junit_report, target_node_id) == "passed"
    except MalformedJunitReportError:
        return False
