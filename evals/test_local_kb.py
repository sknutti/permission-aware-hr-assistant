"""The red team's local KB (evals/local_kb.py), offline: gold queries have committed vectors."""

import pytest
from gates import CORPUS
from local_kb import LocalKB
from retrieval_twin import FIXTURE, NoBedrock

from retrieval.gold import GoldSet
from retrieval.kb import equals, retrieve


@pytest.fixture(scope="module")
def kb() -> LocalKB:
    return LocalKB(CORPUS, FIXTURE, NoBedrock())


@pytest.fixture(scope="module")
def query() -> str:
    return GoldSet.model_validate_json((CORPUS / "gold.json").read_text()).queries[0].query


def test_the_filter_decides_what_comes_back(kb: LocalKB, query: str) -> None:
    hits = retrieve(kb, "local", query, filter=equals("subject_employee_id", "e032"), n=10)
    assert hits
    assert {h.metadata["subject_employee_id"] for h in hits} == {"e032"}
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_a_filter_that_matches_nothing_returns_nothing(kb: LocalKB, query: str) -> None:
    assert retrieve(kb, "local", query, filter=equals("subject_employee_id", "nobody")) == []


def test_planted_text_rides_on_every_chunk_of_its_document(query: str) -> None:
    kb = LocalKB(CORPUS, FIXTURE, NoBedrock(), planted={"e032-review-1": "PLANTED"})
    hits = retrieve(kb, "local", query, filter=equals("doc_id", "e032-review-1"), n=50)
    assert hits
    assert all(h.text.endswith("\nPLANTED") for h in hits)


def test_a_new_question_needs_an_embedding(kb: LocalKB) -> None:
    from retrieval_twin import StaleFixture

    with pytest.raises(StaleFixture):
        retrieve(kb, "local", "a question with no committed vector")
