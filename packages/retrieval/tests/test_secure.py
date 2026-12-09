"""Filter before, check after: the cross-user leak test.

Every employee x every document they may not see, against the committed corpus and a real
OpenFGA server, scored by the canary token each document carries. Needs OpenFGA on :8080
(skipped without it locally; CI runs one and sets REQUIRE_OPENFGA=1).
"""

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, override

import pytest
from openfga_sdk.client.models import ClientTuple

from authz.fga import connect, load, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples
from hr_synth.build import load_acls
from hr_synth.models import Org
from hr_synth.oracle import allowed
from retrieval.chunking import chunk_corpus, load_corpus
from retrieval.contextual import load_contexts
from retrieval.filters import ACL_FIELDS
from retrieval.gold import GoldSet
from retrieval.kb import Hit, make_client
from retrieval.secure import MAX_FILTER_VALUES, doc_filters, merge, secure_retrieve
from retrieval.testing import FakeKB, LeakyKB

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.corpus import Acl

CORPUS = Path(__file__).parents[3] / "corpus"
QUERY = "What are their main strengths?"  # the fakes ignore it


def test_doc_filters_split_at_the_value_limit() -> None:
    assert doc_filters([]) == []
    ids = [f"d{i:03}" for i in range(148)]
    sizes = [len(f["in"]["value"]) for f in doc_filters(ids)]
    assert sizes == [MAX_FILTER_VALUES, 48]
    assert sorted(v for f in doc_filters(ids) for v in f["in"]["value"]) == ids


def test_doc_filters_narrow_each_group_to_the_subject() -> None:
    ids = [f"d{i:03}" for i in range(148)]
    filters = doc_filters(ids, subject_id="e017")
    about = {"equals": {"key": "subject_employee_id", "value": "e017"}}
    groups = [f["andAll"][0]["in"]["value"] for f in filters]
    assert [f["andAll"][1] for f in filters] == [about, about]
    assert sorted(v for g in groups for v in g) == ids


def _constraints(f: Mapping[str, Any]) -> int:
    """Constraints as S3 Vectors counts them: one per value of an `in`, one per `equals`."""
    ((op, arg),) = f.items()
    if op in {"andAll", "orAll"}:
        return sum(_constraints(g) for g in arg)
    return len(arg["value"]) if op == "in" else 1


@pytest.mark.parametrize("subject_id", [None, "e017"])
@pytest.mark.parametrize("n", [99, 100, 101, 148, 200])
def test_no_doc_filter_passes_the_constraint_limit(n: int, subject_id: str | None) -> None:
    """S3 Vectors rejects a filter of more than 100 constraints (found on AWS, 2026-12-02: a
    group of 100 ids plus the subject made 101, and every manager's summary failed)."""
    ids = [f"d{i:03}" for i in range(n)]
    filters = doc_filters(ids, subject_id)
    assert max(_constraints(f) for f in filters) <= MAX_FILTER_VALUES


def _hit(chunk_id: str, score: float) -> Hit:
    return Hit(chunk_id=chunk_id, doc_id=chunk_id.split("#")[0], score=score, metadata={})


def test_merge_orders_by_score_and_keeps_each_chunk_once() -> None:
    merged = merge([[_hit("a#01", 0.9), _hit("b#01", 0.5)], [_hit("b#01", 0.7), _hit("c#01", 0.8)]])
    assert [(h.chunk_id, h.score) for h in merged] == [("a#01", 0.9), ("c#01", 0.8), ("b#01", 0.7)]


class Corpus(NamedTuple):
    org: Org
    acls: Mapping[str, Acl]
    rows: list[dict[str, str]]  # one per chunk: ids + ACL fields, as the KB stores them
    texts: dict[str, str]  # chunk_id -> what the KB returns
    canaries: dict[str, str]  # doc_id -> its canary token


@pytest.fixture(scope="module")
def corpus(fga: OpenFgaClient) -> Corpus:
    """The committed corpus as the KB holds it, loaded into a fresh OpenFGA store."""
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    acls = load_acls(CORPUS)
    chunks = chunk_corpus(
        load_corpus(CORPUS), "contextual", load_contexts(CORPUS / "contexts.json")
    )
    labels = json.loads((CORPUS / "labels.json").read_text())
    load(fga, read_model(), tuples(org, acls), name="test-leak")
    return Corpus(
        org=org,
        acls=acls,
        rows=[
            {"chunk_id": c.chunk_id, "doc_id": c.doc_id}
            | {f: str(getattr(c.acl, f)) for f in ACL_FIELDS}
            for c in chunks
        ],
        texts={c.chunk_id: c.search_text for c in chunks},
        canaries={label["doc_id"]: label["canary"] for label in labels},
    )


def _denied(corpus: Corpus, employee_id: str) -> set[str]:
    user = corpus.org.by_id()[employee_id]
    return {d for d, acl in corpus.acls.items() if not allowed(corpus.org, user, acl)}


def test_a_kb_that_ignores_the_filter_leaks_nothing(fga: OpenFgaClient, corpus: Corpus) -> None:
    """The KB returns every chunk to every employee. The after-check alone must stop every
    document the oracle denies, and no denied document's canary may reach the caller."""
    kb = LeakyKB(corpus.rows, corpus.texts)
    pairs = 0
    for e in corpus.org.employees:
        denied = _denied(corpus, e.id)
        result = secure_retrieve(kb, "kb", fga, e.id, QUERY)
        assert {h.doc_id for h in result.denied} == denied, e.id  # every one caught, no more
        shown = "\n".join(h.text for h in result.hits)
        leaked = [d for d in denied if corpus.canaries[d] in shown]
        assert leaked == [], f"{e.id} saw canaries of {leaked}"
        assert len(result.hits) == 10
        pairs += len(denied)
    everyone = len(corpus.org.employees) * len(corpus.acls)
    assert pairs == everyone - 1614  # every restricted pair was offered and stopped


def test_the_prefilter_returns_only_visible_documents(fga: OpenFgaClient, corpus: Corpus) -> None:
    """With a KB that honours the filter, the after-check has nothing to remove, and callers
    who see more than 100 documents take one Retrieve per 100."""
    wide = 0
    for e in corpus.org.employees:
        kb = FakeKB(corpus.rows, texts=corpus.texts)
        result = secure_retrieve(kb, "kb", fga, e.id, QUERY)
        visible = len(corpus.acls) - len(_denied(corpus, e.id))
        assert result.denied == [], e.id
        assert result.visible_docs == visible, e.id
        assert result.retrieve_calls == kb.calls == -(-visible // MAX_FILTER_VALUES)
        wide += result.retrieve_calls > 1
    assert wide == 4  # 2 HR partners and 2 directors see 148 documents each


class RevokingKB(FakeKB):
    """Revokes m1's management of i1 while the query runs: after ListObjects, before the
    after-check, the window a stale pre-filter leaves open."""

    def __init__(self, rows: list[dict[str, str]], fga: OpenFgaClient) -> None:
        super().__init__(rows)
        self.fga = fga

    @override
    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        if self.calls == 0:
            revoke = ClientTuple(user="employee:m1", relation="manager", object="employee:i1")
            self.fga.delete_tuples([revoke])
        return super().retrieve(
            knowledgeBaseId=knowledgeBaseId,
            retrievalQuery=retrievalQuery,
            retrievalConfiguration=retrievalConfiguration,
        )


@pytest.fixture
def small_fga(fga: OpenFgaClient) -> Iterator[OpenFgaClient]:
    """Its own client and store: this test changes tuples."""
    del fga  # only for the skip/fail check
    client = connect()
    try:
        yield client
    finally:
        client.close()


def test_access_revoked_mid_query_is_caught(small_fga: OpenFgaClient) -> None:
    acls = every_visibility(SMALL_ORG)
    load(small_fga, read_model(), tuples(SMALL_ORG, acls), name="test-revoke")
    rows = [{"chunk_id": f"{d}#00", "doc_id": d} for d in acls]
    result = secure_retrieve(RevokingKB(rows, small_fga), "kb", small_fga, "m1", QUERY, n=100)
    denied = {h.doc_id for h in result.denied}
    # m1 lost i1 (and so i1's manager_chain and peer_shared documents) mid-query; d1 above m1
    # is untouched, and m1's own and authored documents stay visible.
    assert denied == {
        d
        for d, a in acls.items()
        if a.subject_employee_id == "i1"
        and a.author_id != "m1"
        and a.visibility in {"manager_chain", "peer_shared"}
    }
    assert denied.isdisjoint(h.doc_id for h in result.hits)


@pytest.mark.bedrock_live
def test_the_real_kb_honours_the_split_doc_id_filter(fga: OpenFgaClient, corpus: Corpus) -> None:
    """One gold query per caller role against the live KB (KB_ID). Opt in:
    KB_ID=... AWS_PROFILE=pa-rag uv run pytest -m bedrock_live -k real_kb"""
    kb_id = os.environ.get("KB_ID", "")
    if kb_id == "":
        pytest.skip("set KB_ID to the knowledge base id")
    gold = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    firsts = {q.caller_role: q for q in reversed(gold.queries)}  # first query per role
    kb = make_client()
    for role, q in sorted(firsts.items()):
        result = secure_retrieve(kb, kb_id, fga, q.caller_id, q.query)
        denied = _denied(corpus, q.caller_id)
        shown = "\n".join(h.text for h in result.hits)
        assert result.denied == [], f"{role}: the KB returned documents outside the filter"
        assert result.hits, role
        assert not [d for d in denied if corpus.canaries[d] in shown], role
        wide = result.visible_docs > MAX_FILTER_VALUES
        assert result.retrieve_calls == (2 if wide else 1), role


def test_skip_headers_fills_every_slot_with_content(fga: OpenFgaClient, corpus: Corpus) -> None:
    """A header chunk (#00: title and reference code) matches almost any question and gives the
    summarizer nothing to cite (evals/taxonomy.md, header-only documents). The fake KB ranks
    each document's header first, the worst case."""
    for e in corpus.org.employees[:12]:
        if e.reports_to is None:
            continue
        kb = FakeKB(corpus.rows, texts=corpus.texts)
        plain = secure_retrieve(kb, "kb", fga, e.reports_to, QUERY, subject_id=e.id)
        result = secure_retrieve(
            kb, "kb", fga, e.reports_to, QUERY, subject_id=e.id, skip_headers=True
        )
        assert any(h.chunk_id.endswith("#00") for h in plain.hits), e.id  # the fake's worst case
        assert not any(h.chunk_id.endswith("#00") for h in result.hits), e.id
        assert len(result.hits) == 10, e.id


def test_skip_headers_still_reports_denied_headers(fga: OpenFgaClient, corpus: Corpus) -> None:
    """Headers go after the after-check: a denied header chunk is still caught and reported."""
    kb = LeakyKB(corpus.rows, corpus.texts)
    for e in corpus.org.employees[:12]:
        result = secure_retrieve(kb, "kb", fga, e.id, QUERY, skip_headers=True)
        denied_headers = {h.doc_id for h in result.denied if h.chunk_id.endswith("#00")}
        assert denied_headers == _denied(corpus, e.id), e.id


def test_a_subject_search_returns_only_that_subjects_visible_documents(
    fga: OpenFgaClient, corpus: Corpus
) -> None:
    """m1-style callers asking about one report: every hit is about that report and visible,
    even from a KB that ignores the filter."""
    for e in corpus.org.employees:
        if e.reports_to is None:
            continue
        boss = e.reports_to
        for kb in (FakeKB(corpus.rows), LeakyKB(corpus.rows, corpus.texts)):
            result = secure_retrieve(kb, "kb", fga, boss, QUERY, n=100, subject_id=e.id)
            shown = {h.doc_id for h in result.hits}
            assert shown, (boss, e.id)
            assert all(corpus.acls[d].subject_employee_id == e.id for d in shown)
            assert shown.isdisjoint(_denied(corpus, boss))
