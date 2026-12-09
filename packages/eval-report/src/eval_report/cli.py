"""`uv run evals`: run every eval gate (evals/, `pytest -m eval`) and write the report to
results/evals.md and results/evals.json. It takes no arguments, so the report always holds
every gate: for a filtered run, use `uv run pytest -m eval -k ...`, which writes no report.
Exits as pytest does: non-zero if a gate fails."""

import sys
from pathlib import Path

import pytest


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("`uv run evals` takes no arguments (see eval_report.cli)", file=sys.stderr)
        return 2
    root = Path.cwd()
    if not (root / "evals" / "thresholds.toml").is_file():
        print("run `uv run evals` from the repo root", file=sys.stderr)
        return 2
    return int(pytest.main(["-m", "eval", f"--evals-report={root / 'results'}"]))
