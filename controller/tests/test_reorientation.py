"""Tests for modok_controller.execution's M4F.2 contradiction-triggered
re-orientation: handle_verification_failure_reorientation and
record_target_criterion_outcome. Uses a real temp SQLite run ledger
(ooda_decisions/context_retrievals are exercised directly, not mocked)
since the classification logic genuinely depends on persisted decision
history. Each test cites its EARS spec via @spec."""

from __future__ import annotations

from pathlib import Path

from modok_controller.context_compiler import CompiledContext, ContextReference, RetrievalOutcome
from modok_controller.execution import (
    handle_verification_failure_reorientation,
    record_target_criterion_outcome,
)
from modok_controller.policy import ResourceProfile
from modok_controller.resource_guard import GuardOutcome
from modok_controller.run_ledger import (
    create_run_from_candidate,
    get_run,
    load_ooda_decisions,
    transition,
)


def _reach_verifying(run_id, path):
    transition(run_id, "AUTHORIZED", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)


def _bump_transitions(run_id, path):
    """A real RETRY_WAIT -> EXECUTING -> VERIFYING cycle always separates
    any two genuinely distinct verification-failure-handling invocations
    in real operation -- simulated here so two back-to-back test calls
    to handle_verification_failure_reorientation don't collide on the
    same decision identity key (run_retry_count, run_context_retrieval_
    count, transitions_count_at_recording) the way two calls with zero
    intervening transitions would (found while writing these tests)."""
    transition(run_id, "RETRY_WAIT", path=path)
    transition(run_id, "EXECUTING", path=path)
    transition(run_id, "VERIFYING", path=path)

_JUNIT_ONE_FAILURE = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000">'
    '<failure message="f">f</failure></testcase>'
    "</testsuite></testsuites>"
)

_JUNIT_PASSED = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="1">'
    '<testcase classname="test_x" name="test_a" time="0.000" />'
    "</testsuite></testsuites>"
)

_STDOUT_DEEP = """F                                                                        [100%]
=================================== FAILURES ===================================
____________________________________ test_a _____________________________________

    def test_a():
>       assert helper() == 1

test_x.py:4:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

    def helper():
>       return 1 / 0
E       ZeroDivisionError: division by zero

helper.py:2: ZeroDivisionError
=========================== short test summary info ============================
FAILED test_x.py::test_a - ZeroDivisionError: division by zero
1 failed in 0.01s
"""

_STDOUT_OUTSIDE = """F                                                                        [100%]
=================================== FAILURES ===================================
____________________________________ test_a _____________________________________

    def test_a():
>       json.loads(bad)
E       json.decoder.JSONDecodeError: Expecting value

/opt/homebrew/lib/python3.15/json/decoder.py:374: JSONDecodeError
=========================== short test summary info ============================
FAILED test_x.py::test_a - json.decoder.JSONDecodeError: Expecting value
1 failed in 0.01s
"""


def _run(path, admission_key="stagehand:1:h1"):
    run_id = create_run_from_candidate(
        admission_key=admission_key, project_slug="stagehand", repo="rocketmark/stagehand",
        ticket_id="1", pinned_content_hash="h1", issue_author="carol", path=path,
    )
    return get_run(run_id, path=path)


def _compiled(references=()):
    return CompiledContext(
        project_slug="stagehand", ticket_id="1", pinned_commit="h1",
        affected_features=(), references=tuple(references),
    )


class _StepResult:
    def __init__(self, reason, verification_stdout, junit_report):
        self.reason = reason
        self.verification_stdout = verification_stdout
        self.junit_report = junit_report


_ALLOW_ALL_RETRIEVAL = GuardOutcome(allowed=True)


# @spec CTRL-DECIDE-007
def test_reorientation_skips_parse_when_retrieval_budget_exhausted(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)

    def fake_check_retrieval_limits(run, profile, **kw):
        return GuardOutcome(allowed=False, reason="budget_exhausted: context-retrieval budget exhausted")

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not parse")),
        check_retrieval_limits_fn=fake_check_retrieval_limits,
        db_path=path,
    )
    assert result.outcome == "retry"
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "verification_failed_within_compiled_context"
    assert "budget exhausted" in decisions[0]["basis"]


# @spec CTRL-DECIDE-010
def test_reorientation_resolves_new_evidence_and_retries(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    new_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="def helper(): ...")

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=new_ref, capability_used="read_file", outcome="resolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    assert result.outcome == "retry"
    assert "helper.py" in result.reason
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "evidence_beyond_compiled_context"
    assert decisions[0]["incorporated_retrieval_id"] is not None
    assert get_run(run["run_id"], path=path)["context_retrieval_count"] == 1


# @spec CTRL-DECIDE-008
def test_reorientation_duplicate_when_already_in_compiled_context(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    existing_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="x")

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: _compiled(references=(existing_ref,)),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not resolve: already present")
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    assert result.outcome == "retry"
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "verification_failed_within_compiled_context"
    assert get_run(run["run_id"], path=path)["context_retrieval_count"] == 0  # never even attempted


# @spec CTRL-DECIDE-009 (operator refinement: genuinely outside authorized scope)
def test_reorientation_blocks_when_only_frame_is_outside_worktree(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_OUTSIDE, _JUNIT_ONE_FAILURE)

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("should not even attempt to resolve an outside-worktree frame")
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    assert result.outcome == "blocked"
    assert "evidence_outside_authorized_scope" in result.reason
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "evidence_outside_authorized_scope"
    assert get_run(run["run_id"], path=path)["context_retrieval_count"] == 1  # still consumed


# @spec CTRL-DECIDE-009 (path-containment rejection, not merely "looks outside")
def test_reorientation_blocks_when_resolve_rejects_despite_relative_looking_path(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="rejected"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    assert result.outcome == "blocked"
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "evidence_outside_authorized_scope"


def test_reorientation_unresolved_when_candidate_does_not_exist(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    assert result.outcome == "retry"
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "verification_failed_within_compiled_context"


def test_reorientation_no_decision_when_no_failing_test_identified(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", "", "")  # malformed/empty report

    result = handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result,
        compile_context_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not reach")),
        db_path=path,
    )
    assert result.outcome == "retry"
    assert load_ooda_decisions(run["run_id"], path=path) == []


# @spec CTRL-DECIDE-017, CTRL-DECIDE-037
def test_reorientation_repeated_unproductive_after_threshold_with_unchanged_fingerprint(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    existing_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="x")
    profile = ResourceProfile(name="engineering", max_repeated_identical_retrievals=1)

    def run_once():
        return handle_verification_failure_reorientation(
            run, Path("/repo"), verify_result,
            compile_context_fn=lambda *a, **k: _compiled(references=(existing_ref,)),
            load_context_retrievals_fn=lambda *a, **k: [],
            resolve_retrieval_request_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
            check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
            profile=profile,
            db_path=path,
        )

    _reach_verifying(run["run_id"], path)
    run_once()  # run-length 1, at threshold
    _bump_transitions(run["run_id"], path)
    run_once()  # run-length 2, exceeds threshold (1)
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "verification_failed_within_compiled_context"
    assert decisions[1]["classification"] == "repeated_unproductive"


# @spec CTRL-DECIDE-037 (operator refinement: changed fingerprint resets the run, not proof of improvement)
def test_reorientation_changed_fingerprint_resets_repeated_unproductive_without_retrieval(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    existing_ref = ContextReference(kind="code", path="helper.py", status="resolved", excerpt="x")
    profile = ResourceProfile(name="engineering", max_repeated_identical_retrievals=1)

    junit_two_failures = (
        '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
        '<testsuite name="pytest" errors="0" failures="2" skipped="0" tests="2">'
        '<testcase classname="test_x" name="test_a" time="0.000">'
        '<failure message="f">f</failure></testcase>'
        '<testcase classname="test_x" name="test_b" time="0.000">'
        '<failure message="f">f</failure></testcase>'
        "</testsuite></testsuites>"
    )

    def run_once(junit):
        verify_result = _StepResult("tests failed", _STDOUT_DEEP, junit)
        return handle_verification_failure_reorientation(
            run, Path("/repo"), verify_result,
            compile_context_fn=lambda *a, **k: _compiled(references=(existing_ref,)),
            load_context_retrievals_fn=lambda *a, **k: [],
            resolve_retrieval_request_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
            check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
            profile=profile,
            db_path=path,
        )

    _reach_verifying(run["run_id"], path)
    run_once(_JUNIT_ONE_FAILURE)  # run-length 1
    _bump_transitions(run["run_id"], path)
    run_once(junit_two_failures)  # DIFFERENT fingerprint (different failing set) -- resets, run-length 1 again
    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[0]["classification"] == "verification_failed_within_compiled_context"
    assert decisions[1]["classification"] == "verification_failed_within_compiled_context"  # not repeated_unproductive


# ---------------------------------------------------------------------------
# record_target_criterion_outcome
# ---------------------------------------------------------------------------


def test_record_target_criterion_outcome_noop_when_no_prior_decision(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result = _StepResult("tests passed", "", _JUNIT_PASSED)
    record_target_criterion_outcome(run, verify_result, "diff text", db_path=path)
    assert load_ooda_decisions(run["run_id"], path=path) == []


# @spec CTRL-DECIDE-013
def test_record_target_criterion_outcome_verified_when_positively_confirmed_and_unmodified(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result_fail = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result_fail,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    verify_result_pass = _StepResult("tests passed", "", _JUNIT_PASSED)
    diff = "--- a/real_fix.py\n+++ b/real_fix.py\n@@ -1 +1 @@\n-x\n+y\n"
    record_target_criterion_outcome(run, verify_result_pass, diff, db_path=path)

    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[-1]["classification"] == "target_criterion_verified"
    assert decisions[-1]["verification_basis_modified"] == 0


# @spec CTRL-DECIDE-014
def test_record_target_criterion_outcome_unresolved_when_diff_touches_the_test_itself(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result_fail = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result_fail,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    verify_result_pass = _StepResult("tests passed", "", _JUNIT_PASSED)
    diff = "--- a/test_x.py\n+++ b/test_x.py\n@@ -1 +1 @@\n-assert 1==2\n+assert 1==1\n"
    record_target_criterion_outcome(run, verify_result_pass, diff, db_path=path)

    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[-1]["classification"] == "target_criterion_unresolved"
    assert decisions[-1]["verification_basis_modified"] == 1


# @spec CTRL-DECIDE-015
def test_record_target_criterion_outcome_unresolved_when_diff_touches_pytest_config(tmp_path):
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result_fail = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result_fail,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    verify_result_pass = _StepResult("tests passed", "", _JUNIT_PASSED)
    diff = "--- a/conftest.py\n+++ b/conftest.py\n@@ -1 +1 @@\n-x\n+y\n"
    record_target_criterion_outcome(run, verify_result_pass, diff, db_path=path)

    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[-1]["classification"] == "target_criterion_unresolved"
    assert decisions[-1]["verification_basis_modified"] == 1


# @spec CTRL-DECIDE-016
def test_record_target_criterion_outcome_unresolved_when_not_positively_confirmed(tmp_path):
    """A blanket suite-level pass is not enough -- this specific target
    must itself be confirmed passed. Here the junit report the caller
    hands in doesn't even mention the target at all (absent)."""
    path = tmp_path / "run_state.db"
    run = _run(path)
    verify_result_fail = _StepResult("tests failed", _STDOUT_DEEP, _JUNIT_ONE_FAILURE)
    handle_verification_failure_reorientation(
        run, Path("/repo"), verify_result_fail,
        compile_context_fn=lambda *a, **k: _compiled(references=()),
        load_context_retrievals_fn=lambda *a, **k: [],
        resolve_retrieval_request_fn=lambda *a, **k: RetrievalOutcome(
            reference=None, capability_used="read_file", outcome="unresolved"
        ),
        check_retrieval_limits_fn=lambda *a, **k: _ALLOW_ALL_RETRIEVAL,
        db_path=path,
    )

    junit_unrelated_pass = (
        '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
        '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="1">'
        '<testcase classname="test_other" name="test_unrelated" time="0.000" />'
        "</testsuite></testsuites>"
    )
    verify_result_pass = _StepResult("tests passed", "", junit_unrelated_pass)
    record_target_criterion_outcome(run, verify_result_pass, "diff", db_path=path)

    decisions = load_ooda_decisions(run["run_id"], path=path)
    assert decisions[-1]["classification"] == "target_criterion_unresolved"
    assert "absent" in decisions[-1]["basis"]
