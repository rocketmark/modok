"""Deterministic pytest-failure analysis for OODA contradiction-triggered
re-orientation (M4F.2). Every function here is a pure function over text
already captured elsewhere -- no file I/O, no subprocess calls. See
docs/llds/ctrl-ooda-decision.md.

Investigated empirically (not assumed) against this project's actual,
unconfigured pytest default style:
- A traceback frame's path is RELATIVE when it resolves within the
  invocation cwd (worktree root) and ABSOLUTE when it does not -- a real
  probe confirmed a stdlib/third-party frame (`json.decoder`) renders as
  an absolute path (`/opt/.../json/decoder.py:374: ...`) in exactly the
  same default style that renders a repo-internal frame as a relative
  one (`helper.py:2: ...`). This is a property of the string alone, so
  "is this frame inside the authorized worktree" never requires a
  filesystem check here -- the path-containment decision itself still
  belongs to resolve_retrieval_request (CTRL-PROP-012/029), not this
  module; this module only decides which candidate to prefer.
- The deepest frame in a FAILURES block is the last `<path>:<line>: `
  match before the block ends -- confirmed against multi-level call
  chains, including one rewritten here as an operator-requested
  refinement: when a RELATIVE (repo-contained) frame exists anywhere in
  the block, it is preferred over a deeper ABSOLUTE (third-party/stdlib)
  one. A defect whose traceback merely *passes through* library code
  while a repo frame is still present is "incidental" -- the repo frame
  is the actionable one. Only when every frame in the block is absolute
  is the failure "genuinely" outside the authorized scope.

@spec CTRL-DECIDE-001 through CTRL-DECIDE-006, CTRL-DECIDE-025 through CTRL-DECIDE-030
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_FRAME_RE = re.compile(r"^(?P<path>\S+\.py):(?P<line>\d+): ", re.MULTILINE)
_SUMMARY_FAILED_RE = re.compile(r"^FAILED (?P<node_id>\S+) - ")
_BLOCK_HEADER_RE = re.compile(r"^_{5,}\s")
_SUMMARY_DIVIDER_RE = re.compile(r"^=+\s*short test summary info\s*=+")


@dataclass(frozen=True)
class FailureLocation:
    path: str
    line: int
    # True when this location was the only kind of frame available in the
    # target's block -- every frame was an absolute (outside-worktree)
    # path. False when at least one relative (in-repo) frame existed and
    # was preferred instead. Distinguishes "incidental" from "genuinely
    # required" without any filesystem check (operator refinement).
    outside_worktree: bool = False


def _header_name_for(node_id: str) -> str:
    # "test_sample.py::TestGroup::test_method_fails" -> "TestGroup.test_method_fails"
    # "test_sample.py::test_uses_broken_helper" -> "test_uses_broken_helper"
    parts = node_id.split("::")[1:]
    return ".".join(parts) if parts else node_id


def _appears_in_failed_summary(pytest_stdout: str, target_node_id: str) -> bool:
    for line in pytest_stdout.splitlines():
        match = _SUMMARY_FAILED_RE.match(line.strip())
        if match and match.group("node_id") == target_node_id:
            return True
    return False


def _target_failures_block(pytest_stdout: str, target_node_id: str) -> str | None:
    """@spec CTRL-DECIDE-002, CTRL-DECIDE-003, CTRL-DECIDE-004. None when
    the target is not confirmed present in `short test summary info` at
    all, or its own header line can't be found -- never a guess from a
    truncated/ambiguous document."""
    if not _appears_in_failed_summary(pytest_stdout, target_node_id):
        return None

    header_name = _header_name_for(target_node_id)
    lines = pytest_stdout.splitlines()
    start = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if _BLOCK_HEADER_RE.match(stripped) and header_name in stripped:
            start = i + 1
            break
    if start is None:
        return None

    end = len(lines)
    for i in range(start, len(lines)):
        if _BLOCK_HEADER_RE.match(lines[i].strip()) or _SUMMARY_DIVIDER_RE.match(lines[i].strip()):
            end = i
            break
    return "\n".join(lines[start:end])


def find_deepest_failure_location(pytest_stdout: str, target_node_id: str) -> FailureLocation | None:
    """@spec CTRL-DECIDE-001, CTRL-DECIDE-005, CTRL-DECIDE-006. Returns the
    deepest relative (in-repo) frame in target_node_id's own FAILURES
    block when one exists; otherwise the deepest frame overall, flagged
    outside_worktree=True. None if the block cannot be confidently
    located (CTRL-DECIDE-002/003) or contains no `<path>:<line>: `
    frame at all."""
    block = _target_failures_block(pytest_stdout, target_node_id)
    if block is None:
        return None

    matches = list(_FRAME_RE.finditer(block))
    if not matches:
        return None

    relative = [m for m in matches if not m.group("path").startswith("/")]
    if relative:
        winner = relative[-1]
        return FailureLocation(path=winner.group("path"), line=int(winner.group("line")), outside_worktree=False)

    winner = matches[-1]
    return FailureLocation(path=winner.group("path"), line=int(winner.group("line")), outside_worktree=True)


class MalformedJunitReportError(Exception):
    """Raised by parse_junit_outcome when the given text is not parseable
    XML at all -- never silently treated as "absent" or, worse,
    "passed". A caller receiving this must treat verification as
    unconfirmed, the same as any other ReconciliationUnavailableError-
    style failure elsewhere in this plane."""


def _node_id_from_classname(classname: str, name: str) -> str:
    """The exact inverse of _classname_candidates below -- reconstructs
    pytest's own native node-id format ("path/to/test_x.py::name" or
    "...::Class::method") from a junitxml <testcase>'s classname/name
    attributes. Required so failing_node_ids' output is usable as input
    to find_deepest_failure_location/parse_junit_outcome, which both
    expect the native format, not the junitxml attribute pair directly
    -- found and fixed during this milestone's own tests-first work,
    which caught the two functions silently disagreeing on node-id
    shape before any code shipped."""
    path_part = classname.replace(".", "/") + ".py" if classname else ""
    rest = name.replace(".", "::")
    return f"{path_part}::{rest}" if path_part else rest


def _classname_candidates(node_id: str) -> tuple[str, str]:
    """pytest's own --junitxml classname is the module's dotted path
    (e.g. "test_mixed" for "test_mixed.py::test_fails", or
    "pkg.test_deep" for "pkg/test_deep.py::test_x") with the bare
    function/method name as a separate `name` attribute; a class-based
    node id's class segment is folded into `name` as "Class.method", not
    into classname. Returns (expected_classname, expected_name)."""
    path_part, _, rest = node_id.partition("::")
    module_dotted = path_part[:-3].replace("/", ".") if path_part.endswith(".py") else path_part
    name_part = rest.replace("::", ".")
    return module_dotted, name_part


def parse_junit_outcome(junit_xml: str, target_node_id: str) -> str:
    """@spec CTRL-DECIDE-025 through CTRL-DECIDE-029. Returns one of
    "passed" | "failed" | "error" | "skipped" | "absent" | "ambiguous".
    "absent" covers both a genuinely-never-collected test and a report
    reduced to an unrelated module's collection-error testcase
    (confirmed empirically: a collection failure in one file can
    suppress every other file's results from the same report).
    "ambiguous" covers more than one matching <testcase> element --
    never silently picks one. Raises MalformedJunitReportError for
    non-XML input; never returns "passed" in that case."""
    try:
        root = ET.fromstring(junit_xml)
    except ET.ParseError as exc:
        raise MalformedJunitReportError(f"not a valid JUnit XML report: {exc}") from exc

    expected_classname, expected_name = _classname_candidates(target_node_id)
    matches = [
        el for el in root.iter("testcase")
        if el.get("name") == expected_name and el.get("classname") == expected_classname
    ]
    if len(matches) > 1:
        return "ambiguous"
    if not matches:
        return "absent"

    testcase = matches[0]
    if testcase.find("error") is not None:
        return "error"
    if testcase.find("failure") is not None:
        return "failed"
    if testcase.find("skipped") is not None:
        return "skipped"
    return "passed"


def failing_node_ids(junit_xml: str) -> tuple[str, ...]:
    """@spec CTRL-DECIDE-017 support: every node ID whose <testcase> has a
    <failure> or <error> child, sorted, for use in verification_fingerprint.
    Raises MalformedJunitReportError for non-XML input, same as
    parse_junit_outcome."""
    try:
        root = ET.fromstring(junit_xml)
    except ET.ParseError as exc:
        raise MalformedJunitReportError(f"not a valid JUnit XML report: {exc}") from exc

    ids = []
    for el in root.iter("testcase"):
        if el.find("failure") is not None or el.find("error") is not None:
            ids.append(_node_id_from_classname(el.get("classname") or "", el.get("name") or ""))
    return tuple(sorted(ids))


def verification_fingerprint(junit_xml: str, deepest: FailureLocation | None) -> str:
    """@spec CTRL-DECIDE support for CTRL-PROP-034: a deterministic hash
    over the sorted failing-node-ID set and the deepest failure frame
    (if any) for one attempt. Two attempts with the identical fingerprint
    are, by this definition, indistinguishable at the verification level
    -- a CHANGED fingerprint is recorded as a neutral observation of
    *difference*, never itself interpreted as proof of improvement
    (operator refinement: "treat changed fingerprints as new
    observations, not proof of improvement") -- that judgment is made,
    if at all, by the caller's own classification logic using the
    positively-confirmed junit outcome, not by this function or by the
    mere fact the fingerprint changed."""
    try:
        failing = failing_node_ids(junit_xml)
    except MalformedJunitReportError:
        failing = ("<malformed-report>",)
    deepest_repr = f"{deepest.path}:{deepest.line}:{deepest.outside_worktree}" if deepest else "<none>"
    basis = "|".join(failing) + "||" + deepest_repr
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()
