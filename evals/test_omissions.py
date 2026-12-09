"""The omission measure (evals/omissions.py) on the committed corpus. Subject e032 has an
HR-only note with a PIP fact; e024 is their manager and e001 their HR partner."""

import pytest
from gates import CORPUS, EVALS
from omissions import Omissions, rate

CONCERNS = "What concerns have been raised about this person?"


@pytest.fixture(scope="module")
def omissions() -> Omissions:
    return Omissions(CORPUS)


def test_a_fact_is_covered_when_a_claim_cites_its_document(omissions: Omissions) -> None:
    docs = ["e032-review-1", "e032-hr_note-1"]
    result = omissions.measure("e001", "e032", CONCERNS, cited=docs, retrieved=docs)
    assert result.expected == {"e032-concern-1", "e032-pip_note-1"}
    assert result.missed == set()


def test_a_readable_fact_that_no_claim_cites_is_missed(omissions: Omissions) -> None:
    docs = ["e032-review-1", "e032-hr_note-1"]
    result = omissions.measure("e001", "e032", CONCERNS, cited=["e032-review-1"], retrieved=docs)
    assert result.missed == {"e032-pip_note-1"}


def test_a_fact_the_requester_may_not_read_is_not_expected(omissions: Omissions) -> None:
    """The manager may not read the HR-only note, so its PIP fact is not an omission."""
    docs = ["e032-review-1"]
    result = omissions.measure("e024", "e032", CONCERNS, cited=docs, retrieved=docs)
    assert result.expected == {"e032-concern-1"}
    assert result.missed == set()


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (None, {"e032-strength-1", "e032-strength-2", "e032-concern-1"}),
        ("How are they doing against their goals?", {"e032-goal-1", "e032-goal-2"}),
        (
            "What did colleagues say about this person in their peer feedback?",
            {"e032-peer_theme-1", "e032-peer_theme-2"},
        ),
        (
            "What should I know before their next 1:1?",
            {"e032-action_item-1", "e032-action_item-2", "e032-concern-1"},
        ),
    ],
)
def test_only_the_kinds_the_question_asks_about_are_expected(
    omissions: Omissions, question: str | None, expected: set[str]
) -> None:
    result = omissions.measure("e024", "e032", question, cited=[], retrieved=[])
    assert result.expected == expected


def test_an_unknown_question_is_an_error(omissions: Omissions) -> None:
    with pytest.raises(KeyError):
        omissions.measure("e024", "e032", "What is their salary?", cited=[], retrieved=[])


def test_a_fact_retrieval_did_not_return_is_missed_end_to_end_only(omissions: Omissions) -> None:
    """End to end, the PIP fact is missed. For generation only, the model never saw it."""
    docs = ["e032-review-1"]
    result = omissions.measure("e001", "e032", CONCERNS, cited=docs, retrieved=docs)
    assert result.missed == {"e032-pip_note-1"}
    assert result.missed_in_retrieved == set()


def test_the_rate_of_a_run_is_missed_facts_over_expected_facts(omissions: Omissions) -> None:
    coverages = omissions.run(EVALS / "runs" / "2026-12-09b")
    assert len(coverages) == 20
    assert rate(coverages) == 2 / 44
    assert rate(coverages, retrieved_only=True) == 0
