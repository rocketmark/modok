"""modok-controller CLI entry point.

Minimal stub for M1.1 -- just enough for the declared `pyproject.toml` entry
point to resolve. Real subcommands (run, status) land with M1.3/M1.4, once
the run ledger exists to report on.
"""

from __future__ import annotations

import click


@click.group()
@click.version_option()
def cli() -> None:
    """MODOK Controller -- the Execution Controller plane."""


if __name__ == "__main__":
    cli()
