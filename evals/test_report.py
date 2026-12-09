"""The eval report that `uv run evals` writes from the gate results."""

import json
from typing import TYPE_CHECKING

from gates import Result, write_report

if TYPE_CHECKING:
    from pathlib import Path

RESULTS = [
    Result("canary_leaks", 0, "<= 0.0", passed=True),
    Result("retrieval_mrr", 0.9853, ">= 0.98", passed=True),
    Result("omission_rate", 0.07, "<= 0.05", passed=False),
    Result("omission_rate_generation_only", 0, "no gate", passed=True),
]


def test_the_report_has_one_row_per_result(tmp_path: Path) -> None:
    write_report(RESULTS, tmp_path)
    table = (tmp_path / "evals.md").read_text()
    assert "| canary_leaks | 0 | <= 0.0 | pass |" in table
    assert "| retrieval_mrr | 0.9853 | >= 0.98 | pass |" in table
    assert "| omission_rate | 0.07 | <= 0.05 | FAIL |" in table
    assert "| omission_rate_generation_only | 0 | no gate | info |" in table


def test_the_json_report_keeps_every_field(tmp_path: Path) -> None:
    write_report(RESULTS, tmp_path)
    rows = json.loads((tmp_path / "evals.json").read_text())
    assert rows[2] == {"name": "omission_rate", "value": 0.07, "rule": "<= 0.05", "passed": False}
