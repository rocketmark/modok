"""modok-controller CLI entry point.

`benchmark` (M4.6) is the repeatable benchmarking-and-acceptance-test
command this milestone was asked to produce for the MODOK Mac mini --
development verification (this repo's own test suite) and deployment
verification (this command, re-run on the target machine) are kept
distinct on purpose; this command's own report always states which
machine it ran on.
"""

from __future__ import annotations

import json

import click

from modok_controller.benchmark import DEFAULT_CONTEXT_SIZES_TOKENS, format_report, run_benchmark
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


if __name__ == "__main__":
    cli()
