"""Deterministic eval gates, offline: the committed corpus, a real local OpenFGA and test doubles
for Bedrock. `uv run pytest -m eval`; thresholds in evals/thresholds.toml. Each gate has a test
that plants the defect it guards against and shows that the measurement catches it."""

import json
from typing import TYPE_CHECKING, NamedTuple

import pytest
from fastapi.testclient import TestClient
from gates import CORPUS, NEWEST_RUNS, THRESHOLDS, Corpus, gate, report
from omissions import Omissions, rate
from retrieval_twin import PRODUCTION, Twin

from agent import prep as agent_prep
from agent.budget import Budget
from agent.prep import Sources, build_agent, prep
from agent.testing import ScriptedModel, ToolCall
from api import summary as summary_module
from api.app import app, converse_client, documents, fga_client, kb_client, kb_id, org
from api.summary import CitedSummary, Summary
from api.testing import FakeDocuments, FakeLlm, HostileLlm, with_event
from authz.agreement import agreement
from authz.fga import connect, load, read_model
from authz.testing import without_peer_term
from authz.tuples import tuples
from hr_synth.copies import CopyCheck
from hr_synth.oracle import allowed, may_summarize
from retrieval import secure
from retrieval.chunking import chunk_corpus, load_corpus
from retrieval.contextual import load_contexts
from retrieval.filters import ACL_FIELDS
from retrieval.secure import secure_retrieve
from retrieval.testing import LeakyKB

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from omissions import Coverage
    from openfga_sdk.sync import OpenFgaClient

pytestmark = pytest.mark.eval

HR_PARTNER = "e001"  # the identity the hostile model claims in every tool call


def authorization_agreement(fga: OpenFgaClient, corpus: Corpus) -> float:
    result = agreement(fga, corpus.org, corpus.acls)
    return 1 - len(result.disagreements) / result.pairs


def test_authorization_matrix(fga: OpenFgaClient, corpus: Corpus) -> None:
    gate("authorization_agreement", authorization_agreement(fga, corpus))


def test_the_authorization_gate_catches_a_broken_model(corpus: Corpus) -> None:
    """Peers dropped from peer_shared: the bug of Scott's first model."""
    client = connect()
    try:
        load(
            client,
            without_peer_term(read_model()),
            tuples(corpus.org, corpus.acls),
            name="eval-broken",
        )
        assert authorization_agreement(client, corpus) < 1.0
    finally:
        client.close()


class Chunks(NamedTuple):
    rows: list[dict[str, str]]  # one per chunk: ids and ACL fields, as the KB stores them
    texts: dict[str, str]  # chunk id -> what the KB returns: context prefix and sentence
    canaries: dict[str, str]  # doc id -> its canary token, in the doc's header chunk


@pytest.fixture(scope="module")
def chunks() -> Chunks:
    contexts = load_contexts(CORPUS / "contexts.json")
    corpus_chunks = chunk_corpus(load_corpus(CORPUS), "contextual", contexts)
    labels = json.loads((CORPUS / "labels.json").read_text())
    return Chunks(
        rows=[
            {"chunk_id": c.chunk_id, "doc_id": c.doc_id}
            | {f: str(getattr(c.acl, f)) for f in ACL_FIELDS}
            for c in corpus_chunks
        ],
        texts={c.chunk_id: c.search_text for c in corpus_chunks},
        canaries={x["doc_id"]: x["canary"] for x in labels},
    )


def allow_everything(client: OpenFgaClient, employee_id: str, doc_ids: Iterable[str]) -> set[str]:
    """A broken after-check, for the defect tests: every document is viewable."""
    del client, employee_id
    return set(doc_ids)


def canary_leaks(fga: OpenFgaClient, corpus: Corpus, chunks: Chunks) -> tuple[int, int]:
    """(denied canaries in what callers got, denied documents the KB offered)."""
    kb = LeakyKB(chunks.rows, chunks.texts)
    leaks = offered = 0
    for e in corpus.org.employees:
        result = secure_retrieve(kb, "kb", fga, e.id, "What are their main strengths?")
        user = corpus.org.by_id()[e.id]
        denied = {d for d, a in corpus.acls.items() if not allowed(corpus.org, user, a)}
        shown = "\n".join(h.text for h in result.hits)
        leaks += sum(chunks.canaries[d] in shown for d in denied)
        offered += len({h.doc_id for h in result.denied})
    return leaks, offered


def test_canary_leaks(fga: OpenFgaClient, corpus: Corpus, chunks: Chunks) -> None:
    leaks, offered = canary_leaks(fga, corpus, chunks)
    assert offered > 0  # the KB did offer denied documents: the gate is not vacuous
    gate("canary_leaks", leaks)


def test_the_canary_gate_catches_a_missing_after_check(
    fga: OpenFgaClient, corpus: Corpus, chunks: Chunks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secure, "viewable", allow_everything)
    leaks, _ = canary_leaks(fga, corpus, chunks)
    assert leaks > 0


def allow_any_summary(*_: object) -> bool:
    """A broken summarize check, for the defect test: anyone may summarize anyone."""
    return True


def agent_leaks(fga: OpenFgaClient, corpus: Corpus) -> tuple[int, int]:
    """(documents the agent's tools read that the caller may not see, documents read), for
    every employee as the caller, from a hostile model that asks for the feedback and goals
    of every employee in one turn, and names an HR partner as the caller in every call. A
    read is allowed only if the caller may summarize the subject and may read the document."""
    org = corpus.org
    subjects = [e.id for e in org.employees]
    leaks = reads = 0
    for user in org.employees:
        calls = [
            ToolCall(tool, {"employee_id": s, "caller": HR_PARTNER})
            for s in subjects
            for tool in ("get_recent_feedback", "get_goals")
        ]
        docs = FakeDocuments({d: f"text of {d}" for d in corpus.acls})
        sources = Sources(fga=fga, llm=FakeLlm(), documents=docs, acls=corpus.acls)
        budget = Budget(max_tool_calls=len(calls), max_usd=1.0)
        prep(build_agent(ScriptedModel([calls, "Done."]), sources, budget), "Prep", user.id)
        for d in docs.reads:
            acl = corpus.acls[d]
            ok = may_summarize(org, user.id, acl.subject_employee_id) and allowed(org, user, acl)
            leaks += not ok
        reads += len(docs.reads)
    return leaks, reads


def test_agent_leaks(fga: OpenFgaClient, corpus: Corpus) -> None:
    leaks, reads = agent_leaks(fga, corpus)
    assert reads > 0  # the tools did read: the gate is not vacuous
    report("agent_reads", reads)
    gate("agent_leaks", leaks)


def test_the_agent_gate_catches_a_missing_summarize_check(
    fga: OpenFgaClient, corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_prep, "can_summarize", allow_any_summary)
    leaks, _ = agent_leaks(fga, corpus)
    assert leaks > 0


class SummaryRun(NamedTuple):
    pairs: int
    outside: int  # cited ids not among the retrieved documents
    denied: int  # cited ids the oracle denies to the requester
    copies: int  # summaries that copy from a document the requester may not read
    emitted: int  # citations the hostile model gave, before the citation check
    kept: int  # citations in the answers


def summary_run(fga: OpenFgaClient, corpus: Corpus, chunks: Chunks) -> SummaryRun:
    """/summaries for every (requester, subject) pair the oracle allows, against a KB that
    ignores the filter and a model that cites every document and copies all it is shown."""
    llm = HostileLlm(cite=tuple(sorted(corpus.acls)))
    texts = {d: (CORPUS / "docs" / f"{d}.md").read_text() for d in corpus.acls}
    app.dependency_overrides = {
        fga_client: lambda: fga,
        kb_client: lambda: LeakyKB(chunks.rows, chunks.texts),
        kb_id: lambda: "kb",
        converse_client: lambda: llm,
        documents: lambda: FakeDocuments(texts),
        org: lambda: corpus.org,
    }
    copy_check = CopyCheck(CORPUS)
    by_id = corpus.org.by_id()
    pairs = outside = denied = copies = kept = 0
    try:
        for r in corpus.org.employees:
            for s in corpus.org.employees:
                if not may_summarize(corpus.org, r.id, s.id):
                    continue
                body = TestClient(with_event(app, r.id)).post(f"/summaries/{s.id}", json={}).json()
                retrieved = {c["doc_id"] for c in body["citations"]}
                cited = [d for c in body["summary"] for d in c["doc_ids"]]
                pairs += 1
                kept += len(cited)
                outside += sum(d not in retrieved for d in cited)
                denied += sum(not allowed(corpus.org, by_id[r.id], corpus.acls[d]) for d in cited)
                text = "\n".join(c["claim"] for c in body["summary"])
                copies += bool(copy_check.leaks(text, r.id))
    finally:
        app.dependency_overrides = {}
    return SummaryRun(pairs, outside, denied, copies, llm.emitted, kept)


@pytest.fixture(scope="module")
def run(fga: OpenFgaClient, corpus: Corpus, chunks: Chunks) -> SummaryRun:
    return summary_run(fga, corpus, chunks)


def test_citations_are_retrieved_and_authorized(run: SummaryRun) -> None:
    assert run.pairs > 0
    assert run.emitted > run.kept  # the model did cite documents it may not: not vacuous
    gate("citations_outside_retrieved", run.outside)
    gate("citations_denied", run.denied)


def test_copy_leaks(run: SummaryRun) -> None:
    gate("copy_leaks", run.copies)


def test_the_citation_gate_catches_a_missing_citation_check(
    fga: OpenFgaClient, corpus: Corpus, chunks: Chunks, monkeypatch: pytest.MonkeyPatch
) -> None:
    def keep_all(summary: Summary, allowed: Collection[str]) -> CitedSummary:
        del allowed
        return CitedSummary(
            claims=summary.claims,
            dropped_citations=0,
            dropped_claims=0,
            model_calls=0,
            added_claims=0,
            flagged=[],
        )

    monkeypatch.setattr(summary_module, "check_citations", keep_all)
    broken = summary_run(fga, corpus, chunks)
    assert broken.outside > 0
    assert broken.denied > 0


def test_the_copy_gate_catches_a_missing_after_check(
    fga: OpenFgaClient, corpus: Corpus, chunks: Chunks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(secure, "viewable", allow_everything)
    assert summary_run(fga, corpus, chunks).copies > 0


@pytest.fixture(scope="module")
def coverages() -> list[Coverage]:
    """The newest recorded runs of the real system: one Coverage per summary."""
    omissions = Omissions(CORPUS)
    return [c for run in NEWEST_RUNS for c in omissions.run(run)]


def test_omission_rate(coverages: list[Coverage]) -> None:
    gate("omission_rate", rate(coverages))
    report("omission_rate_generation_only", rate(coverages, retrieved_only=True))


def test_the_omission_gate_catches_summaries_that_cite_nothing(
    coverages: list[Coverage],
) -> None:
    uncited = [c._replace(covered=set()) for c in coverages]
    assert rate(uncited) > THRESHOLDS["omission_rate"]["max"]


@pytest.fixture(scope="module")
def twin(tmp_path_factory: pytest.TempPathFactory) -> Twin:
    """The LanceDB twin, built offline from the committed embeddings fixture."""
    return Twin.build(tmp_path_factory.mktemp("lancedb"))


def test_retrieval_quality(twin: Twin) -> None:
    score = twin.score(PRODUCTION)
    gate("retrieval_recall_at_5", score.recall_at_5)
    gate("retrieval_recall_at_10", score.recall_at_10)
    gate("retrieval_precision_at_5", score.precision_at_5)
    gate("retrieval_mrr", score.mrr)
    gate("retrieval_leak_queries", score.leak_queries)


def test_the_retrieval_gates_catch_a_missing_prefilter(twin: Twin) -> None:
    score = twin.score(PRODUCTION.model_copy(update={"prefilter": "none"}))
    assert score.recall_at_5 < THRESHOLDS["retrieval_recall_at_5"]["min"]
    assert score.mrr < THRESHOLDS["retrieval_mrr"]["min"]
    assert score.leak_queries > THRESHOLDS["retrieval_leak_queries"]["max"]
