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


def gate(name: str, value: float) -> None:
    """Fail unless `value` meets the threshold named `name`; record it for the report."""
    limit = THRESHOLDS[name]
    if "min" in limit:
        passed, rule = value >= limit["min"], f">= {limit['min']}"
    else:
        passed, rule = value <= limit["max"], f"<= {limit['max']}"
    RESULTS.append((name, value, rule, passed))
    assert passed, f"gate {name}: {value} is not {rule}"


class Corpus(NamedTuple):
    org: Org
    acls: Mapping[str, Acl]
