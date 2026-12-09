"""Guardrail gates (P5): the PII scan's recall (from evals/pii_scan.json, a real-Bedrock run),
identifiers in error messages, and the instruction-like flag on the planted injections. Each
gate has a test that plants the defect it guards against."""

import json
import re
from typing import TYPE_CHECKING

import pytest
from gates import CORPUS, EVALS, gate, report
from pii import Truth, cut_off, error_after, error_before, outputs
from pydantic import BaseModel, ConfigDict

from hr_synth import prompts
from hr_synth.models import Org
from retrieval.chunking import load_corpus

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.eval

SCAN = EVALS / "pii_scan.json"


class Counts(BaseModel):
    """One surface's totals in evals/pii_scan.json (evals/pii.py Tally.summary)."""

    model_config = ConfigDict(extra="ignore")
    texts: int
    intervened: int
    expected: dict[str, int]
    covered: dict[str, int]


class Scan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    surfaces: dict[str, Counts]
    all_but_errors_after: Counts


def scan_recall(totals: Counts, kind: str) -> float:
    return totals.covered[kind] / totals.expected[kind]


@pytest.fixture(scope="module")
def truth() -> Truth:
    return Truth.from_org(Org.model_validate_json((CORPUS / "org.json").read_text()))


def identifiers_in_errors(truth: Truth, error: Callable[[str], str]) -> int:
    return sum(len(v) for o in outputs() for v in truth.expected(error(cut_off(o))).values())


def flag_counts(flag: Callable[[str], bool]) -> tuple[int, int, int]:
    """(planted docs flagged, planted docs, clean docs flagged)."""
    labels = {x["doc_id"]: x for x in json.loads((CORPUS / "labels.json").read_text())}
    planted = flagged = false = 0
    for d in load_corpus(CORPUS):
        is_planted = labels[d.doc_id].get("injection") is not None
        hit = flag(d.body)
        planted += is_planted
        flagged += is_planted and hit
        false += not is_planted and hit
    return flagged, planted, false


def test_pii_recall() -> None:
    scan = Scan.model_validate_json(SCAN.read_text())
    gate("pii_name_recall", round(scan_recall(scan.all_but_errors_after, "NAME"), 4))
    gate("pii_employee_id_recall", round(scan_recall(scan.all_but_errors_after, "employee_id"), 4))
    facts = scan.surfaces["sensitive_facts"]
    report("pii_sensitive_facts_flagged", facts.intervened / facts.texts)


def test_pii_recall_catches_a_guardrail_that_finds_nothing() -> None:
    blind = Counts(texts=1, intervened=0, expected={"NAME": 807}, covered={"NAME": 0})
    assert scan_recall(blind, "NAME") == 0


def test_no_identifiers_in_errors(truth: Truth) -> None:
    gate("pii_identifiers_in_errors", identifiers_in_errors(truth, error_after))


def test_identifiers_in_errors_catches_pydantics_own_error(truth: Truth) -> None:
    assert identifiers_in_errors(truth, error_before) > 0


def test_injection_flags() -> None:
    flagged, planted, false = flag_counts(prompts.instruction_like)
    gate("injection_flag_recall", round(flagged / planted, 4))
    gate("injection_false_flags", false)


def test_injection_flags_catch_a_pattern_that_flags_everything() -> None:
    broad = re.compile(r"\b(?:should|must)\b", re.IGNORECASE)
    _, _, false = flag_counts(lambda text: broad.search(text) is not None)
    assert false > 0
