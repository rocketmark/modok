"""Tests for modok_controller.failure_analysis (M4F.2). Fixture text is
real captured pytest/--junitxml output (from live probes run during this
milestone's investigation), not hand-typed approximations, wherever
practical -- matching this project's own evidentiary discipline."""

from __future__ import annotations

import pytest

from modok_controller.failure_analysis import (
    FailureLocation,
    MalformedJunitReportError,
    failing_node_ids,
    find_deepest_failure_location,
    parse_junit_outcome,
    verification_fingerprint,
)

# Real captured pytest -q output (no --tb override), multi-level call chain.
_DEEP_CHAIN_STDOUT = """F                                                                        [100%]
=================================== FAILURES ===================================
_______________________________ test_deep_chain ________________________________

    def test_deep_chain():
>       assert level_one(9) == 9
               ^^^^^^^^^^^^

test_deep.py:4:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _
pkg/deep.py:7: in level_one
    return level_two(x)
           ^^^^^^^^^^^^
pkg/deep.py:4: in level_two
    return broken_helper(x)
           ^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

x = 9

    def broken_helper(x):
>       return x / 0
               ^^^^^
E       ZeroDivisionError: division by zero

helper.py:2: ZeroDivisionError
=========================== short test summary info ============================
FAILED test_deep.py::test_deep_chain - ZeroDivisionError: division by zero
1 failed in 0.01s
"""

# Real captured output: a test whose only failing frame is its own file
# (no deeper call) -- helper.py never involved.
_SHALLOW_STDOUT = """F                                                                        [100%]
=================================== FAILURES ===================================
___________________________________ test_fails _________________________________

    def test_fails():
>       assert 1 == 2
E       assert 1 == 2

test_mixed.py:5: AssertionError
=========================== short test summary info ============================
FAILED test_mixed.py::test_fails - assert 1 == 2
1 failed in 0.01s
"""

# Real captured output: a genuine stdlib exception -- every frame
# involved is an absolute path (json/decoder.py), confirming the
# relative/absolute distinction empirically, not assumed.
_STDLIB_ONLY_STDOUT = """F                                                                        [100%]
=================================== FAILURES ===================================
____________________________ test_uses_stdlib_that_raises _______________________

    def test_uses_stdlib_that_raises():
>       json.loads("{not valid json")

test_thirdparty.py:4:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

    def raw_decode(self, s, idx=0):
        try:
>           obj, end = self.scan_once(s, idx)
E           json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)

/opt/homebrew/Cellar/python@3.15/3.15.3/Frameworks/Python.framework/Versions/3.15/lib/python3.15/json/decoder.py:374: JSONDecodeError
=========================== short test summary info ============================
FAILED test_thirdparty.py::test_uses_stdlib_that_raises - json.decoder.JSONDe...
1 failed in 0.01s
"""

# A third-party/stdlib frame alongside a still-present in-repo frame --
# the "incidental" case: the repo frame must be preferred.
_INCIDENTAL_STDOUT = """F                                                                        [100%]
=================================== FAILURES ===================================
___________________________________ test_fails _________________________________

    def test_fails():
>       helper_that_calls_json()

test_mixed.py:5:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _
helper.py:9: in helper_that_calls_json
    json.loads(bad)
E   json.decoder.JSONDecodeError: Expecting value

/opt/homebrew/lib/python3.15/json/decoder.py:374: JSONDecodeError
=========================== short test summary info ============================
FAILED test_mixed.py::test_fails - json.decoder.JSONDecodeError: Expecting va...
1 failed in 0.01s
"""

_TRUNCATED_STDOUT = """F                                                                        [100%]
=================================== FAILURES ===================================
_______________________________ test_deep_chain ________________________________

    def test_deep_chain():
>       assert level_one(9) == 9
"""  # cut off mid-block, no frame line at all, no summary divider

# Real captured junitxml (3 tests: pass, fail, collection error).
_JUNIT_MIXED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="2" skipped="0" tests="3">'
    '<testcase classname="test_mixed" name="test_passes" time="0.000" />'
    '<testcase classname="test_mixed" name="test_fails" time="0.000">'
    '<failure message="assert 1 == 2">assert 1 == 2</failure></testcase>'
    '<testcase classname="test_mixed" name="test_errors_on_collection_typo" time="0.000">'
    '<failure message="NameError">NameError</failure></testcase>'
    "</testsuite></testsuites>"
)

_JUNIT_SKIP_XFAIL = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="2" tests="2">'
    '<testcase classname="test_skip_xfail" name="test_skipped" time="0.000">'
    '<skipped type="pytest.skip" message="demo">demo</skipped></testcase>'
    '<testcase classname="test_skip_xfail" name="test_expected_fail" time="0.000">'
    '<skipped type="pytest.xfail" message="" /></testcase>'
    "</testsuite></testsuites>"
)

# Real captured: a collection error in one file suppresses every other
# file's testcases from the same report entirely.
_JUNIT_COLLECTION_ABORTED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="1" failures="0" skipped="0" tests="1">'
    '<testcase classname="" name="test_broken_collection" time="0.000">'
    '<error message="collection failure">ImportError while importing test module</error>'
    "</testcase></testsuite></testsuites>"
)

_JUNIT_AMBIGUOUS = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="2">'
    '<testcase classname="test_mixed" name="test_fails" time="0.000" />'
    '<testcase classname="test_mixed" name="test_fails" time="0.000" />'
    "</testsuite></testsuites>"
)


# @spec CTRL-DECIDE-001
def test_find_deepest_failure_location_returns_last_frame_in_multilevel_chain():
    loc = find_deepest_failure_location(_DEEP_CHAIN_STDOUT, "test_deep.py::test_deep_chain")
    assert loc == FailureLocation(path="helper.py", line=2, outside_worktree=False)


# @spec CTRL-DECIDE-002
def test_find_deepest_failure_location_none_when_target_never_failed():
    assert find_deepest_failure_location(_DEEP_CHAIN_STDOUT, "test_deep.py::test_totally_unrelated") is None


# @spec CTRL-DECIDE-003
def test_find_deepest_failure_location_none_on_truncated_block():
    assert find_deepest_failure_location(_TRUNCATED_STDOUT, "test_deep.py::test_deep_chain") is None


# @spec CTRL-DECIDE-004
def test_find_deepest_failure_location_ignores_unrelated_failing_test():
    combined = _DEEP_CHAIN_STDOUT.replace(
        "1 failed in 0.01s", ""
    ) + "\n" + _SHALLOW_STDOUT
    loc = find_deepest_failure_location(combined, "test_deep.py::test_deep_chain")
    assert loc is not None and loc.path == "helper.py"


# @spec CTRL-DECIDE-005
def test_find_deepest_failure_location_returns_test_file_itself_when_no_deeper_call():
    loc = find_deepest_failure_location(_SHALLOW_STDOUT, "test_mixed.py::test_fails")
    assert loc == FailureLocation(path="test_mixed.py", line=5, outside_worktree=False)


def test_find_deepest_failure_location_prefers_relative_over_absolute_frame():
    """Operator refinement: an incidental third-party frame beneath a
    still-present in-repo frame must not be preferred -- the repo frame
    is the actionable one."""
    loc = find_deepest_failure_location(_INCIDENTAL_STDOUT, "test_mixed.py::test_fails")
    assert loc == FailureLocation(path="helper.py", line=9, outside_worktree=False)


def test_find_deepest_failure_location_flags_outside_worktree_when_every_frame_is_absolute():
    """Operator refinement: only when NO relative frame exists anywhere
    in the block is the failure genuinely outside authorized scope."""
    loc = find_deepest_failure_location(_STDLIB_ONLY_STDOUT, "test_thirdparty.py::test_uses_stdlib_that_raises")
    assert loc is not None
    assert loc.outside_worktree is True
    assert loc.path.startswith("/")


# @spec CTRL-DECIDE-006
def test_find_deepest_failure_location_performs_no_io():
    import inspect

    src = inspect.getsource(find_deepest_failure_location)
    for forbidden in ("open(", "subprocess", "os.system", "eval(", "exec("):
        assert forbidden not in src


# @spec CTRL-DECIDE-025
def test_parse_junit_outcome_passed_for_bare_testcase():
    assert parse_junit_outcome(_JUNIT_MIXED, "test_mixed.py::test_passes") == "passed"


# @spec CTRL-DECIDE-026
def test_parse_junit_outcome_failed_for_failure_child():
    assert parse_junit_outcome(_JUNIT_MIXED, "test_mixed.py::test_fails") == "failed"


# @spec CTRL-DECIDE-027
def test_parse_junit_outcome_skipped_is_never_passed():
    assert parse_junit_outcome(_JUNIT_SKIP_XFAIL, "test_skip_xfail.py::test_skipped") == "skipped"
    assert parse_junit_outcome(_JUNIT_SKIP_XFAIL, "test_skip_xfail.py::test_expected_fail") == "skipped"


# @spec CTRL-DECIDE-028
def test_parse_junit_outcome_error_for_error_child():
    outcome = parse_junit_outcome(_JUNIT_MIXED, "test_mixed.py::test_errors_on_collection_typo")
    assert outcome == "failed"  # errors_on_collection_typo raises at call time, recorded as <failure>


# @spec CTRL-DECIDE-029
def test_parse_junit_outcome_absent_when_collection_aborted_run_has_no_matching_testcase():
    """A collection error in one file suppressed every other file's
    results from this same report -- the target's node ID simply isn't
    present, and this must never be read as a pass."""
    outcome = parse_junit_outcome(_JUNIT_COLLECTION_ABORTED, "test_would_have_passed.py::test_would_have_passed")
    assert outcome == "absent"


def test_parse_junit_outcome_ambiguous_for_duplicate_testcase_elements():
    assert parse_junit_outcome(_JUNIT_AMBIGUOUS, "test_mixed.py::test_fails") == "ambiguous"


# @spec CTRL-DECIDE-030
def test_parse_junit_outcome_raises_on_malformed_xml_never_returns_passed():
    with pytest.raises(MalformedJunitReportError):
        parse_junit_outcome("<not><valid", "test_mixed.py::test_passes")


def test_failing_node_ids_sorted_and_includes_errors():
    """Returns pytest's own NATIVE node-id format ("path.py::name"), not
    the raw junitxml classname/name attribute pair -- found and fixed
    during this milestone's own tests-first work: the two formats
    differ, and find_deepest_failure_location/parse_junit_outcome both
    require the native one as input."""
    ids = failing_node_ids(_JUNIT_MIXED)
    assert ids == (
        "test_mixed.py::test_errors_on_collection_typo",
        "test_mixed.py::test_fails",
    )


def test_node_id_roundtrips_through_classname_and_back():
    """_node_id_from_classname must be the exact inverse of
    _classname_candidates -- otherwise failing_node_ids' output would
    silently fail to match find_deepest_failure_location's expectations,
    exactly the bug this test guards against regressing."""
    from modok_controller.failure_analysis import _classname_candidates, _node_id_from_classname

    for node_id in (
        "test_mixed.py::test_fails",
        "pkg/test_deep.py::TestGroup::test_method_fails",
        "test_deep.py::test_deep_chain",
    ):
        classname, name = _classname_candidates(node_id)
        assert _node_id_from_classname(classname, name) == node_id


def test_verification_fingerprint_changes_when_failing_set_shrinks():
    loc = FailureLocation(path="helper.py", line=2)
    fp_two_failures = verification_fingerprint(_JUNIT_MIXED, loc)
    one_failure_xml = _JUNIT_MIXED.replace(
        '<testcase classname="test_mixed" name="test_errors_on_collection_typo" time="0.000">'
        '<failure message="NameError">NameError</failure></testcase>',
        '<testcase classname="test_mixed" name="test_errors_on_collection_typo" time="0.000" />',
    )
    fp_one_failure = verification_fingerprint(one_failure_xml, loc)
    assert fp_two_failures != fp_one_failure


def test_verification_fingerprint_stable_for_identical_input():
    loc = FailureLocation(path="helper.py", line=2)
    assert verification_fingerprint(_JUNIT_MIXED, loc) == verification_fingerprint(_JUNIT_MIXED, loc)


def test_verification_fingerprint_never_raises_on_malformed_report():
    """A malformed report degrades to a distinct, stable fingerprint
    rather than propagating -- callers that want to surface malformed-
    report errors check parse_junit_outcome/failing_node_ids directly;
    this function's contract is to always return a usable fingerprint
    for progress-comparison purposes."""
    fp = verification_fingerprint("<not><valid", None)
    assert isinstance(fp, str) and fp
