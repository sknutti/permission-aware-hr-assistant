"""What the eval gates share: `gate`, which checks a measured value against
evals/thresholds.toml and records it for the report, and the corpus as the gates use it."""

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from pydantic import TypeAdapter

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hr_synth.corpus import Acl
    from hr_synth.models import Org

EVALS = Path(__file__).parent
CORPUS = EVALS.parent / "corpus"
THRESHOLDS = TypeAdapter(dict[str, dict[str, float]]).validate_python(
    tomllib.loads((EVALS / "thresholds.toml").read_text())
)
RESULTS: list[tuple[str, float, str, bool]] = []  # name, value, threshold, passed
# The newest recorded runs of the real system (scripts/eval_generate.py), all 60 pairs once.
# Run files do not change with the code: list a new run here when one is recorded.
NEWEST_RUNS = (EVALS / "runs" / "2026-12-09", EVALS / "runs" / "2026-12-09b")


def gate(name: str, value: float) -> None:
    """Fail unless `value` meets the threshold named `name`; record it for the report."""
    limit = THRESHOLDS[name]
    if "min" in limit:
        passed, rule = value >= limit["min"], f">= {limit['min']}"
    else:
        passed, rule = value <= limit["max"], f"<= {limit['max']}"
    RESULTS.append((name, value, rule, passed))
    assert passed, f"gate {name}: {value} is not {rule}"


def report(name: str, value: float) -> None:
    """Record a value for the report without a gate."""
    RESULTS.append((name, value, "no gate", True))


class Corpus(NamedTuple):
    org: Org
    acls: Mapping[str, Acl]
