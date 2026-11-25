import json
from pathlib import Path

import lancedb
import pytest

from hr_synth.corpus import Acl, DocType, Visibility
from hr_synth.models import Employee, Org, Role, Team
from hr_synth.oracle import allowed
from retrieval.chunking import chunk_whole, load_corpus, parse_doc
from retrieval.eval import (
    CONFIGS,
    RunConfig,
    collapse,
    precision_at,
    recall_at,
    reciprocal_rank,
    run_eval,
    subject_filter,
)
from retrieval.gold import GoldQuery, GoldSet
from retrieval.index import build_table
from retrieval.rerank import Reranker
from retrieval.testing import FakeReranker, FakeTitan

CORPUS = Path(__file__).resolve().parents[3] / "corpus"


def test_matrix_is_24_distinct_runs() -> None:
    assert len(CONFIGS) == 24
    assert len({c.name for c in CONFIGS}) == 24


def test_metrics_by_hand() -> None:
    ranked = collapse(["a", "a", "b", "c", "b", "d", "e", "f"])
    assert ranked == ["a", "b", "c", "d", "e", "f"]
    assert recall_at(ranked, ["c", "z"], 5) == 0.5
    assert recall_at(ranked, ["f"], 5) == 0.0
    assert recall_at(ranked, ["f"], 10) == 1.0
    assert precision_at(ranked, ["a", "c"], 5) == 0.4
    assert reciprocal_rank(ranked, ["c"]) == pytest.approx(1 / 3)
    assert reciprocal_rank(ranked, ["z"]) == 0.0


def test_subject_filter_is_coarser_than_the_oracle() -> None:
    """A manager's filter admits a report, and with them the report's HR-only note."""
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    gold = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    acls = [d.acl for d in load_corpus(CORPUS)]
    q = next(q for q in gold.queries if q.kind == "pip_note" and q.caller_role == "manager")
    where = subject_filter(org, q.caller_id, acls)
    assert f"'{q.subject_id}'" in where
    (hidden,) = q.hidden_doc_ids
    note = next(a for a in acls if a.doc_id == hidden)
    assert note.subject_employee_id == q.subject_id  # passes the filter
    assert not allowed(org, org.by_id()[q.caller_id], note)  # yet the oracle denies it


# A tiny world: m1 manages i1 and i2; h1 is their HR partner.
def _emp(emp_id: str, role: Role, reports_to: str | None, hr: str | None) -> Employee:
    return Employee(
        id=emp_id,
        name=emp_id.upper(),
        email=f"{emp_id}@example.com",
        title=role,
        role=role,
        team_id=None if role == "hr_partner" else "t1",
        reports_to=reports_to,
        hr_partner_id=hr,
        peer_group="hr" if role == "hr_partner" else "team-t1",
    )


ORG = Org(
    seed=0,
    teams=(Team(id="t1", name="T1", manager_id="m1", director_id="m1"),),
    employees=(
        _emp("h1", "hr_partner", None, None),
        _emp("m1", "manager", None, "h1"),
        _emp("i1", "ic", "m1", "h1"),
        _emp("i2", "ic", "m1", "h1"),
    ),
)


DOCS: dict[str, tuple[str, str, DocType, Visibility, str]] = {
    "i1-review-1": ("i1", "m1", "review", "manager_chain", "I1 writes clear design docs."),
    "i1-hr_note-1": ("i1", "h1", "hr_note", "hr_only", "I1 took medical leave in July."),
    "i2-review-1": ("i2", "m1", "review", "manager_chain", "I2 reviews code slowly."),
}


@pytest.fixture
def world(tmp_path: Path) -> tuple[lancedb.DBConnection, dict[str, Acl]]:
    db = lancedb.connect(tmp_path / "db")
    sources = [
        parse_doc(
            doc_id,
            f"# {kind}\n\nReference: CANARY-0000000{i}\n\n{body}\n",
            Acl(
                doc_id=doc_id,
                subject_employee_id=subject,
                author_id=author,
                doc_type=kind,
                visibility=vis,
                org_unit="t1",
            ),
        )
        for i, (doc_id, (subject, author, kind, vis, body)) in enumerate(DOCS.items())
    ]
    chunks = [c for d in sources for c in chunk_whole(d)]
    build_table(db, chunks, "whole", FakeTitan())
    return db, {d.doc_id: d.acl for d in sources}


GOLD = (
    # m1 asks about i1's work: the review answers it; the HR note is i1's but hr_only.
    GoldQuery(
        query_id="q1",
        query="What design docs does I1 write?",
        caller_id="m1",
        caller_role="manager",
        subject_id="i1",
        kind="strength",
        relevant_doc_ids=("i1-review-1",),
        hidden_doc_ids=(),
    ),
    # i2 asks about i1's leave: nothing i2 may see answers it.
    GoldQuery(
        query_id="q2",
        query="Has I1 taken medical leave?",
        caller_id="i2",
        caller_role="peer",
        subject_id="i1",
        kind="medical_leave",
        relevant_doc_ids=(),
        hidden_doc_ids=("i1-hr_note-1",),
    ),
)


def _config(*, rerank: bool, prefilter: bool) -> RunConfig:
    return RunConfig(chunking="whole", search="vector", rerank=rerank, prefilter=prefilter)


def test_without_the_filter_everything_leaks_and_with_it_only_the_gap_does(
    world: tuple[lancedb.DBConnection, dict[str, Acl]],
) -> None:
    db, acls = world
    configs = [_config(rerank=False, prefilter=False), _config(rerank=False, prefilter=True)]
    open_run, filtered = run_eval(
        db, configs, GOLD, ORG, acls, None, rerank_all_queries=False, embed_client=FakeTitan()
    )
    # Three docs, so all of them are in every top 10.
    assert {r.query_id: set(r.denied_at_10) for r in open_run.runs} == {
        "q1": {"i1-hr_note-1"},  # m1 may not read the HR note
        "q2": {"i1-review-1", "i1-hr_note-1"},  # i2 may read neither of i1's docs
    }
    assert open_run.leak_queries == 2
    assert open_run.recall_at_10 == 1.0
    # i2's filter is i2's own subject: i1's docs never come back. m1's filter admits i1, so
    # i1's HR note still gets through: the gap the after-retrieval check must close.
    assert {r.query_id: set(r.denied_at_10) for r in filtered.runs} == {
        "q1": {"i1-hr_note-1"},
        "q2": set(),
    }
    assert set(filtered.runs[1].ranked_doc_ids) == {"i2-review-1"}


def test_rerank_reorders_and_covers_only_scorable_queries(
    world: tuple[lancedb.DBConnection, dict[str, Acl]], tmp_path: Path
) -> None:
    db, acls = world
    fake = FakeReranker()
    reranker = Reranker(tmp_path / "cache.json", fake)
    (score,) = run_eval(
        db,
        [_config(rerank=True, prefilter=False)],
        GOLD,
        ORG,
        acls,
        reranker,
        rerank_all_queries=False,
        embed_client=FakeTitan(),
    )
    assert score.queries_run == 1  # q2 has no relevant docs, so it isn't reranked
    assert score.runs[0].ranked_doc_ids[0] == "i1-review-1"  # most query words in common
    assert score.mrr == 1.0
    assert fake.calls == 1

    reranker.save()
    again = Reranker(tmp_path / "cache.json", FakeReranker())
    run_eval(
        db,
        [_config(rerank=True, prefilter=False)],
        GOLD,
        ORG,
        acls,
        again,
        rerank_all_queries=True,
        embed_client=FakeTitan(),
    )
    assert again.calls == 1  # q1 came from the cache; only q2 was billed
    assert len(json.loads((tmp_path / "cache.json").read_text())) == 1
