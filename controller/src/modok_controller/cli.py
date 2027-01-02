"""modok-controller CLI entry point.

`benchmark` (M4.6) is the repeatable benchmarking-and-acceptance-test
command this milestone was asked to produce for the MODOK Mac mini --
development verification (this repo's own test suite) and deployment
verification (this command, re-run on the target machine) are kept
distinct on purpose; this command's own report always states which
machine it ran on.

`budget`/`pause`/`resume` (M4G, docs/llds/ctrl-resource-guard.md) are the
operator control surface this milestone's requirements ask for -- reusing
this existing CLI rather than a new dashboard, and ADR-0009's
human-operator-allowlist check rather than a new authorization mechanism.

@spec CTRL-BUDGET-011 through CTRL-BUDGET-015
"""

from __future__ import annotations

import json

import click

from modok_controller.benchmark import DEFAULT_CONTEXT_SIZES_TOKENS, format_report, run_benchmark
from modok_controller.policy import ActorType, PolicyConfig, is_authorized_actor
from modok_controller.resource_guard import reconcile_assignment_usage
from modok_controller.run_ledger import (
    block_run,
    get_run,
    record_budget_extension,
    resume_from_budget_extension,
    update_assignment_budget,
)
from modok_controller.worker_adapter import WORKER_BACKEND_NAME


@click.group()
@click.version_option()
def cli() -> None:
    """MODOK Controller -- the Execution Controller plane."""


@cli.command("benchmark")
@click.option(
    "--context-size",
    "context_sizes",
    multiple=True,
    type=int,
    help="Target context size in tokens. Repeatable. Defaults to 2000/4000/8000.",
)
@click.option("--backend-name", default=WORKER_BACKEND_NAME, help="Configured [[llm.backends]] name to use.")
@click.option("--json", "as_json", is_flag=True, default=False, help="Output the full report as JSON.")
def benchmark_cmd(context_sizes: tuple[int, ...], backend_name: str, as_json: bool) -> None:
    """Run the M4 benchmark-and-acceptance-test suite against a real,
    configured local worker backend. No fakes -- this is the one place
    that's the deliberate point, not a gap."""
    sizes = context_sizes or DEFAULT_CONTEXT_SIZES_TOKENS
    report = run_benchmark(sizes, backend_name=backend_name)

    if as_json:
        from dataclasses import asdict

        click.echo(json.dumps(asdict(report), indent=2, default=str))
        return

    click.echo(format_report(report))
    if not all(r.passed for r in report.results):
        raise SystemExit(1)


def _authorize_operator(run_id: str, operator: str) -> dict:
    """@spec CTRL-BUDGET-011 -- reuses is_authorized_actor exactly as the
    GitHub authorization gate does (ADR-0009), with actor_type fixed to
    HUMAN: a CLI invocation has no GitHub actor-type signal to classify,
    so the allowlist-membership half of that check is what this command
    actually enforces. Raises SystemExit(1) (no ledger mutation) when the
    run doesn't exist, its project isn't enrolled, or `operator` is not
    on that project's approved_operators."""
    run = get_run(run_id)
    if run is None:
        raise SystemExit(f"no such run: {run_id}")
    policy_config = PolicyConfig.load()
    policy = policy_config.project(run["project_slug"])
    if policy is None:
        raise SystemExit(f"project {run['project_slug']!r} is not enrolled")
    if not is_authorized_actor(operator, ActorType.HUMAN, policy):
        raise SystemExit(f"operator {operator!r} is not an approved human operator for this project")
    return run


def _require_state(run: dict, allowed_states: tuple[str, ...]) -> None:
    """Independent review finding 4: checked BEFORE any mutation in every
    command below, not only at the final transition call. Without this,
    a repeated/mistimed invocation (e.g. `budget extend` run twice after
    the first already resumed the run) would still perform its earlier
    side effects -- recording a new budget_extensions row,
    re-pointing the budget ceiling -- before failing only at the last
    step (the transition itself). Checking state first makes a
    no-op-or-error outcome genuinely a no-op: zero mutation, not a
    partial one."""
    if run["state"] not in allowed_states:
        raise SystemExit(
            f"run {run['run_id']} is at state {run['state']!r}; expected one of {allowed_states}"
        )


@cli.group("budget")
def budget_group() -> None:
    """Inspect or extend a run's resource budget (M4G)."""


@budget_group.command("show")
@click.argument("run_id")
def budget_show_cmd(run_id: str) -> None:
    """@spec CTRL-BUDGET-013: reconciles usage first so the displayed
    totals are current, not stale."""
    run = get_run(run_id)
    if run is None:
        raise SystemExit(f"no such run: {run_id}")
    totals = reconcile_assignment_usage(run_id)
    click.echo(f"run_id: {run_id}")
    click.echo(f"state: {run['state']} (blocked_reason: {run['blocked_reason']})")
    click.echo(f"resource_profile: {run['resource_profile']}")
    click.echo(
        f"tokens used: {totals.total_tokens} / {run['assignment_token_budget']} "
        f"(prompt={totals.tokens_prompt}, completion={totals.tokens_completion}, "
        f"reasoning={totals.tokens_reasoning})"
    )
    click.echo(f"cloud spend used: ${totals.cost_usd:.4f} / ${run['assignment_cloud_budget_usd']:.4f}")


@budget_group.command("extend")
@click.argument("run_id")
@click.option("--tokens", "tokens", type=int, default=None, help="New assignment_token_budget value.")
@click.option("--cloud-usd", "cloud_usd", type=float, default=None, help="New assignment_cloud_budget_usd value.")
@click.option("--operator", required=True, help="GitHub login; must be an approved human operator.")
@click.option("--reason", "justification", required=True, help="Why this extension is authorized.")
def budget_extend_cmd(run_id: str, tokens: int | None, cloud_usd: float | None, operator: str, justification: str) -> None:
    """@spec CTRL-BUDGET-012: requires exactly one of --tokens/--cloud-usd,
    authorized by an approved human operator; refuses (no mutation) when
    the run isn't currently resumable (CTRL-RUN-030)."""
    if (tokens is None) == (cloud_usd is None):
        raise SystemExit("specify exactly one of --tokens or --cloud-usd")
    run = _authorize_operator(run_id, operator)
    _require_state(run, ("BLOCKED",))

    extension_type = "extend_tokens" if tokens is not None else "extend_cloud_usd"
    amount = tokens if tokens is not None else cloud_usd
    record_budget_extension(run_id, extension_type, amount, operator, justification)
    update_assignment_budget(run_id, token_budget=tokens, cloud_budget_usd=cloud_usd)
    resume_from_budget_extension(run_id)

    run = get_run(run_id)
    column = "assignment_token_budget" if tokens is not None else "assignment_cloud_budget_usd"
    click.echo(f"run {run_id} resumed: state={run['state']}, {column}={amount}")


@cli.command("pause")
@click.argument("run_id")
@click.option("--operator", required=True, help="GitHub login; must be an approved human operator.")
@click.option("--reason", "justification", required=True, help="Why this run is being paused.")
def pause_cmd(run_id: str, operator: str, justification: str) -> None:
    """@spec CTRL-BUDGET-014."""
    run = _authorize_operator(run_id, operator)
    _require_state(run, ("AUTHORIZED", "EXECUTING"))
    block_run(run_id, "paused_by_operator")
    record_budget_extension(run_id, "resume", None, operator, justification)
    click.echo(f"run {run_id} paused by {operator}")


@cli.command("resume")
@click.argument("run_id")
@click.option("--operator", required=True, help="GitHub login; must be an approved human operator.")
def resume_cmd(run_id: str, operator: str) -> None:
    """@spec CTRL-BUDGET-015."""
    run = _authorize_operator(run_id, operator)
    _require_state(run, ("BLOCKED",))
    resume_from_budget_extension(run_id)
    run = get_run(run_id)
    click.echo(f"run {run_id} resumed: state={run['state']}")


if __name__ == "__main__":
    cli()
