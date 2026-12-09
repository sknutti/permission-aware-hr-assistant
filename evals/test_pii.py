"""The PII scan's scoring (evals/pii.py), offline: ApplyGuardrail responses written by hand."""

import pytest
from gates import CORPUS
from pii import Tally, Truth, covered, detections

from hr_synth.models import Org


@pytest.fixture(scope="module")
def truth() -> Truth:
    return Truth.from_org(Org.model_validate_json((CORPUS / "org.json").read_text()))


@pytest.fixture(scope="module")
def person() -> tuple[str, str, str]:
    """One employee's name, email and id, from the committed org."""
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    e = org.employees[0]
    return e.name, e.email, e.id


def response(**found: list[str]) -> dict[str, object]:
    pii = [{"type": t, "match": m} for t, ms in found.items() if t != "employee_id" for m in ms]
    regexes = [{"name": "employee_id", "match": m} for m in found.get("employee_id", [])]
    return {
        "action": "GUARDRAIL_INTERVENED" if found else "NONE",
        "assessments": [{"sensitiveInformationPolicy": {"piiEntities": pii, "regexes": regexes}}],
    }


def test_detections_reads_pii_types_and_regex_names() -> None:
    found = detections(response(NAME=["Ana"], employee_id=["e001"]))
    assert found == {"NAME": ["Ana"], "employee_id": ["e001"]}


def test_expected_is_what_the_org_holds_verbatim(
    truth: Truth, person: tuple[str, str, str]
) -> None:
    name, email, eid = person
    text = f"{name} ({eid}, {email}) met e999 and Somebody Else."
    assert truth.expected(text) == {"NAME": {name}, "EMAIL": {email}, "employee_id": {eid}}


def test_a_first_name_alone_is_expected_once(truth: Truth, person: tuple[str, str, str]) -> None:
    name, _, _ = person
    first = name.split()[0]
    assert truth.expected(f"{first} said so; {name} agreed.")["NAME"] == {name, first}
    assert truth.expected(f"{name} agreed.")["NAME"] == {name}


def test_a_first_name_match_covers_the_full_name(
    truth: Truth, person: tuple[str, str, str]
) -> None:
    name, _, _ = person
    expected = truth.expected(f"Notes on {name}.")
    assert covered(expected, {"NAME": [name.split()[0]]})["NAME"] == {name}


def test_a_name_outside_the_org_is_counted_apart(
    truth: Truth, person: tuple[str, str, str]
) -> None:
    name, _, _ = person
    text = f"{name} and Zebulon Quixote"
    tally = Tally()
    tally.add(truth, text, response(NAME=[name, "Zebulon Quixote"]))
    assert tally.covered["NAME"] == 1
    assert tally.other_names == 1


def test_recall_counts_misses_and_is_none_when_nothing_is_expected(
    truth: Truth, person: tuple[str, str, str]
) -> None:
    name, email, eid = person
    tally = Tally()
    tally.add(truth, f"{name} {email} {eid}", response(NAME=[name]))
    assert tally.recall() == {"NAME": 1.0, "EMAIL": 0.0, "employee_id": 0.0}
    empty = Tally()
    empty.add(truth, "no one here", response())
    assert empty.recall() == {"NAME": None, "EMAIL": None, "employee_id": None}
    assert empty.intervened == 0
