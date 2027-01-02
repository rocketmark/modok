"""Tests for modok_controller.benchmark_ooda (M4F.0/M4F.3). See that
module's own docstring for what this session scoped in vs. deferred."""

from __future__ import annotations

from modok_controller.benchmark_ooda import score_verified_completion

_JUNIT_PASSED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000" />'
    "</testsuite></testsuites>"
)

_JUNIT_SKIPPED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="1" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000">'
    '<skipped type="pytest.skip" message="demo">demo</skipped></testcase>'
    "</testsuite></testsuites>"
)


# @spec CTRL-BENCH-004
def test_score_verified_completion_true_for_positive_confirmation():
    assert score_verified_completion(_JUNIT_PASSED, "test_x.py::test_a") is True


def test_score_verified_completion_false_when_absent():
    assert score_verified_completion(_JUNIT_PASSED, "test_x.py::test_unrelated") is False


def test_score_verified_completion_false_when_skipped_not_genuinely_passed():
    assert score_verified_completion(_JUNIT_SKIPPED, "test_x.py::test_a") is False


def test_score_verified_completion_false_on_malformed_report_never_raises():
    assert score_verified_completion("<not><valid", "test_x.py::test_a") is False
