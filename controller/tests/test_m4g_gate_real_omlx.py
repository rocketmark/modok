"""The M4G acceptance gate, live: real oMLX + Bifrost in the loop, against
a disposable fixture repo -- not hermetic fakes. Demonstrates, for real:

  - Real assignment-level accounting reconciled against Bifrost's own
    logs.db (not a fake).
  - Budget exhaustion producing a safe, explicit BLOCKED outcome.
  - No further inference dispatch once blocked.
  - An authorized CLI extension resuming the run for real.
  - Persisted consumption surviving a simulated controller restart.
  - No double-counting across repeated reconciliation.
  - Fail-closed behavior when accounting data is unreachable.

Modeled on test_m4c_gate_real_omlx.py's own pattern: only compile_context
(no real enrolled Quine project for this disposable fixture) and GitHub
(#45) are faked; the worker call, resource_guard checks, run ledger, and
CLI commands are all real. Routes through the "bifrost" backend entry in
~/.modok/config.toml specifically (not the default "local-mlx-qwen",
which bypasses Bifrost's own accounting entirely) so reconciliation has
a real logs.db row to read.
"""

from __future__ import annotations

import functools
import subprocess

import pytest
from click.testing import CliRunner

from modok_controller.cli import cli
from modok_controller.context_compiler import CompiledContext, ContextReference
from modok_controller.execution import run_executing_step
from modok_controller.policy import ActorType, ProjectPolicy, ResourceProfile
from modok_controller.resource_guard import check_preflight_limits, reconcile_assignment_usage
from modok_controller.run_ledger import (
    LiveIssueState,
    authorize,
    check_before_execution,
    create_run_from_candidate,
    get_run,
    load_usage_totals,
)
from modok_controller.worker_adapter import invoke_worker
from modok_controller.worktree import (
    create_worktree,
    reset_worktree,
    worktree_exists,
    worktree_handle_for,
)

#: The one [[llm.backends]] entry in ~/.modok/config.toml with
#: accounting="bifrost" -- routes through the real Bifrost gateway
#: (port 8090) rather than direct oMLX, so a real call produces a real
#: logs.db row this test's reconciliation can read.
BIFROST_BACKEND_NAME = "bifrost"

_WIDGET_PY = "def double(x):\n    return x\n"
_TEST_WIDGET_PY = "import widget\n\ndef test_double():\n    assert widget.double(3) == 6\n"
_OBJECTIVE = (
    "widget.py's double(x) function has a bug: it returns x unchanged instead of "
    "doubling it. Fix it to return x * 2."
)


def _run_git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def widget_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init", "-q", "-b", "main")
    _run_git(repo, "config", "user.email", "t@t.com")
    _run_git(repo, "config", "user.name", "t")
    (repo / "widget.py").write_text(_WIDGET_PY)
    (repo / "test_widget.py").write_text(_TEST_WIDGET_PY)
    _run_git(repo, "add", ".")
    _run_git(repo, "commit", "-q", "-m", "widget feature, double() has a real bug")
    return repo


def _head_sha(repo) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()


def test_m4g_real_accounting_exhaustion_extension_and_restart_safety(widget_repo, tmp_path, monkeypatch):
    sha = _head_sha(widget_repo)

    def fake_compile_context(project_slug, ticket_id, repo_path):
        return CompiledContext(
            project_slug=project_slug, ticket_id=ticket_id, pinned_commit=sha,
            affected_features=("widget",),
            references=(
                ContextReference(kind="code", path="widget.py", status="resolved", excerpt=_WIDGET_PY),
                ContextReference(kind="test", path="test_widget.py", status="resolved", excerpt=_TEST_WIDGET_PY),
            ),
            issue_summary=_OBJECTIVE,
        )

    db_path = tmp_path / "run_state.db"
    policy_path = tmp_path / "policy.toml"
    policy_path.write_text(
        '[[projects]]\nproject_slug = "widget-project"\nrepo = "example/widget-project"\n'
        'approved_operators = ["alice"]\n'
    )
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)
    monkeypatch.setattr("modok_controller.run_ledger.RUN_STATE_PATH", db_path)

    policy = ProjectPolicy(
        project_slug="widget-project", repo="example/widget-project",
        approved_operators=frozenset(("alice",)), local_repo_path=widget_repo,
    )
    worktrees_root = tmp_path / "worktrees"
    handle_for = functools.partial(worktree_handle_for, worktrees_root=worktrees_root)
    real_executing_step = functools.partial(
        run_executing_step,
        compile_context_fn=fake_compile_context,
        invoke_worker_fn=functools.partial(invoke_worker, backend_name=BIFROST_BACKEND_NAME),
        create_worktree_fn=functools.partial(create_worktree, worktrees_root=worktrees_root),
        worktree_exists_fn=lambda rid: worktree_exists(rid, worktrees_root=worktrees_root),
        reset_worktree_fn=reset_worktree,
        worktree_handle_for_fn=handle_for,
    )

    def live_state(run):
        return LiveIssueState(
            actor_login="alice", actor_type=ActorType.HUMAN,
            content_hash=run["pinned_content_hash"], label_present=True,
        )

    dispatch_count = {"n": 0}

    def counting_executing_step(run, repo_path, **kwargs):
        dispatch_count["n"] += 1
        return real_executing_step(run, repo_path, **kwargs)

    # --- Step A: one real call, through real Bifrost, to get a real baseline. ---
    run_id_a = create_run_from_candidate(
        admission_key="m4g-gate-a", project_slug="widget-project", repo=policy.repo,
        ticket_id="9201", pinned_content_hash="content-hash-a", issue_author="alice", path=db_path,
    )
    authorize(run_id_a, policy, live_state(get_run(run_id_a, path=db_path)), path=db_path)
    generous_profile = ResourceProfile(
        name="live-baseline", assignment_token_budget=500_000, assignment_cloud_budget_usd=None,
        active_context_token_budget=8_000, reserved_output_tokens=2_000,
    )
    check_before_execution(run_id_a, live_state(get_run(run_id_a, path=db_path)), profile=generous_profile, path=db_path)
    run_a = get_run(run_id_a, path=db_path)

    try:
        step_a_result = counting_executing_step(
            run_a, policy.local_repo_path, db_path=db_path, profile=generous_profile
        )
    except Exception as exc:
        pytest.skip(f"real Bifrost/oMLX call unreachable: {exc}")

    print(f"\n--- M4G live gate step A: {step_a_result.outcome} / {step_a_result.reason} ---")
    assert dispatch_count["n"] == 1
    if "worker call failed" in step_a_result.reason:
        # run_executing_step catches connection/timeout failures itself
        # and returns a StepResult rather than raising -- this is the
        # equivalent "backend unreachable" skip the try/except above
        # can't catch directly.
        pytest.skip(f"real Bifrost/oMLX call unreachable: {step_a_result.reason}")

    # --- Accounting-visibility-lag fix, demonstrated with REAL timing:
    # run_executing_step (just called, real dispatch) sets a pending
    # reservation BEFORE invoking the worker -- confirm it is really
    # there, then confirm a follow-up preflight check against a tight
    # budget is refused using that reservation, checked IMMEDIATELY
    # (before the patient reconciliation retry loop below gives Bifrost's
    # write time to become visible) -- the adversarial case this fix
    # exists for: the first call's real usage might still be completely
    # invisible to reconciliation at this exact moment. ---
    run_a_after_dispatch = get_run(run_id_a, path=db_path)
    reserved = run_a_after_dispatch["pending_reservation_tokens"]
    print(f"--- M4G live gate: pending reservation after real dispatch = {reserved} tokens ---")
    assert reserved == generous_profile.active_context_token_budget + generous_profile.reserved_output_tokens

    immediate_totals = reconcile_assignment_usage(run_id_a, run_ledger_db_path=db_path)
    print(
        f"--- M4G live gate: reconciled total IMMEDIATELY after dispatch = {immediate_totals.total_tokens} "
        f"(0 here means the real write-visibility lag hasn't resolved yet) ---"
    )

    # Budget deliberately set to 2x the worst-case-next-call minus one --
    # chosen so that neither "reconciled total (0, lag not resolved) +
    # worst-case-next-call alone" NOR "the reservation alone" would trip
    # this budget by itself; only COUNTING THE OUTSTANDING RESERVATION
    # on top of the next call's own worst case does. This isolates the
    # reservation's real, necessary contribution from the pre-existing
    # worst-case-ceiling check (finding 1) instead of conflating the two.
    worst_case = generous_profile.active_context_token_budget + generous_profile.reserved_output_tokens
    tight_profile = ResourceProfile(
        name="live-tight-budget", assignment_token_budget=(2 * worst_case) - 1, assignment_cloud_budget_usd=None,
        active_context_token_budget=generous_profile.active_context_token_budget,
        reserved_output_tokens=generous_profile.reserved_output_tokens,
    )
    immediate_guard_outcome = check_preflight_limits(
        dict(run_a_after_dispatch, assignment_token_budget=tight_profile.assignment_token_budget),
        tight_profile,
        reconcile_assignment_usage_fn=functools.partial(reconcile_assignment_usage, run_ledger_db_path=db_path),
        db_path=db_path,
    )
    assert immediate_guard_outcome.allowed is False, (
        f"budget={tight_profile.assignment_token_budget} is exactly 2x worst-case({worst_case}) minus one -- "
        f"reconciled total (still near 0, real lag not yet resolved) plus the next call's own worst case "
        f"alone ({worst_case}) would NOT exceed this budget; only adding the real dispatch's still-"
        f"outstanding reservation ({reserved}) on top does. If this passes, the reservation is not actually "
        f"being counted -- a real enforcement gap, not a documented limitation."
    )
    assert "outstanding (unconfirmed)" in immediate_guard_outcome.reason
    print(f"--- M4G live gate: immediate follow-up check correctly refused: {immediate_guard_outcome.reason} ---")
    print(
        f"--- M4G live gate: this specifically proves the OUTSTANDING RESERVATION was necessary -- "
        f"budget ({tight_profile.assignment_token_budget}) exceeds one worst-case ({worst_case}) alone; "
        f"only counting the reservation on top pushed the total over it ---"
    )

    # --- Real assignment-level accounting against Bifrost (not a fake). ---
    # Found live, not assumed: Bifrost's log write is not always
    # synchronously visible to a read-only query the instant the call
    # returns -- a real, short write-visibility lag, not a reconciliation
    # bug. Retrying briefly here is the verification's own accommodation
    # for that; resource_guard.py itself does NOT retry (a genuinely
    # absent row and a momentarily-delayed one are indistinguishable from
    # one read, so it correctly stays conservative) -- flagged as a real,
    # documented limitation in the LLD rather than silently worked around
    # in production code.
    import time

    totals_a = None
    for attempt in range(10):
        totals_a = reconcile_assignment_usage(run_id_a, run_ledger_db_path=db_path)
        if totals_a.total_tokens > 0:
            break
        time.sleep(1)
    print(f"--- M4G live gate: reconciled real usage = {totals_a} (after {attempt + 1} attempt(s)) ---")
    assert totals_a.total_tokens > 0, (
        "a real Bifrost-routed call should report real nonzero token usage "
        "(waited up to 10s for Bifrost's log write to become visible)"
    )
    assert totals_a.cost_confirmed in (True, False)  # real value, whichever Bifrost actually reports

    # --- No double-counting across repeated reconciliation (same run). ---
    totals_a_again = reconcile_assignment_usage(run_id_a, run_ledger_db_path=db_path)
    assert totals_a_again == totals_a, "reconciling twice in a row must not double-count"

    # --- Persisted consumption survives a simulated controller restart:
    # a fresh load_usage_totals call, no in-memory state reused. ---
    restarted_totals = load_usage_totals(run_id_a, path=db_path)
    assert restarted_totals == totals_a

    # --- Step B: budget exhaustion and safe blocking, using the REAL
    # observed usage from step A as the ceiling -- the next call's
    # worst-case reservation (active_context_token_budget +
    # reserved_output_tokens) must push this over budget, demonstrating
    # the hard-ceiling preflight check with real numbers. ---
    run_id_b = create_run_from_candidate(
        admission_key="m4g-gate-b", project_slug="widget-project", repo=policy.repo,
        ticket_id="9202", pinned_content_hash="content-hash-b", issue_author="alice", path=db_path,
    )
    authorize(run_id_b, policy, live_state(get_run(run_id_b, path=db_path)), path=db_path)
    tiny_profile = ResourceProfile(
        name="live-tiny-budget",
        assignment_token_budget=totals_a.total_tokens,  # exactly what one real call already used
        assignment_cloud_budget_usd=None,
        active_context_token_budget=8_000, reserved_output_tokens=2_000,
    )
    check_before_execution(run_id_b, live_state(get_run(run_id_b, path=db_path)), profile=tiny_profile, path=db_path)

    guard_outcome = check_preflight_limits(
        get_run(run_id_b, path=db_path), tiny_profile,
        reconcile_assignment_usage_fn=functools.partial(reconcile_assignment_usage, run_ledger_db_path=db_path),
    )
    assert guard_outcome.allowed is False
    assert guard_outcome.reason.startswith("budget_exhausted")
    print(f"--- M4G live gate step B: preflight correctly refused BEFORE dispatch: {guard_outcome.reason} ---")

    from modok_controller.run_ledger import block_run

    block_run(run_id_b, guard_outcome.reason, path=db_path)
    assert get_run(run_id_b, path=db_path)["state"] == "BLOCKED"

    # --- No further inference dispatch after blocking -- exercised
    # through the real orchestrator (_advance_run), not just the guard
    # function in isolation: BLOCKED is a terminal state, so
    # _advance_run must return immediately without ever reaching
    # dispatch. ---
    from modok_controller.orchestrator import _advance_run

    dispatch_count["n"] = 0
    _advance_run(run_id_b, policy, live_state, db_path, run_executing_step_fn=counting_executing_step)
    assert dispatch_count["n"] == 0, "no real worker call may be dispatched once the run is blocked"
    assert get_run(run_id_b, path=db_path)["state"] == "BLOCKED"  # _advance_run didn't alter it either

    second_guard_outcome = check_preflight_limits(
        get_run(run_id_b, path=db_path), tiny_profile,
        reconcile_assignment_usage_fn=functools.partial(reconcile_assignment_usage, run_ledger_db_path=db_path),
    )
    assert second_guard_outcome.allowed is False
    assert dispatch_count["n"] == 0

    # --- Authorized extension and successful resumption, via the REAL CLI. ---
    extend_result = CliRunner().invoke(
        cli,
        [
            "budget", "extend", run_id_b, "--tokens", str(totals_a.total_tokens + 100_000),
            "--operator", "alice", "--reason", "live verification: extend past the real baseline usage",
        ],
    )
    assert extend_result.exit_code == 0, extend_result.output
    run_b_resumed = get_run(run_id_b, path=db_path)
    assert run_b_resumed["state"] == "EXECUTING"
    assert run_b_resumed["assignment_token_budget"] == totals_a.total_tokens + 100_000
    print(f"--- M4G live gate step B: authorized extension resumed the run: {extend_result.output.strip()} ---")

    # --- Correct handling of missing/delayed accounting information:
    # point reconciliation at a logs.db that does not exist (simulating
    # Bifrost being unreachable) -- must fail closed, never silently
    # report zero/unlimited usage, even though this run IS really under
    # budget. ---
    unreachable_reconcile_fn = functools.partial(
        reconcile_assignment_usage,
        run_ledger_db_path=db_path,
        logs_db_path=tmp_path / "definitely-does-not-exist-logs.db",
    )
    missing_data_outcome = check_preflight_limits(
        get_run(run_id_b, path=db_path), tiny_profile,
        reconcile_assignment_usage_fn=unreachable_reconcile_fn,
    )
    assert missing_data_outcome.allowed is False
    assert "could not be confirmed" in missing_data_outcome.reason
    print(
        f"--- M4G live gate: missing accounting data correctly failed closed "
        f"(not zero/unlimited): {missing_data_outcome.reason} ---"
    )
