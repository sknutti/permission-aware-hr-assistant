from typing import TYPE_CHECKING

import lancedb

from hr_synth.corpus import Acl
from retrieval.chunking import Chunk, chunk_contextual, parse_doc
from retrieval.embed import embed
from retrieval.filters import ACL_FIELDS
from retrieval.gold import GoldQuery
from retrieval.index import build_table, table_name
from retrieval.lance import vector_search
from retrieval.spotcheck import pick_queries, spot_check
from retrieval.testing import TINY_ORG, FakeKB, FakeTitan

if TYPE_CHECKING:
    from pathlib import Path

    from retrieval.gold import CallerRole, Scope


def _doc(doc_id: str, subject: str, body: str) -> list[Chunk]:
    doc = parse_doc(
        doc_id,
        f"# Review\n\nReference: CANARY-{doc_id[:8]:0>8}\n\n{body}\n",
        Acl(
            doc_id=doc_id,
            subject_employee_id=subject,
            author_id="m1",
            doc_type="review",
            visibility="manager_chain",
            org_unit="t1",
        ),
    )
    contexts = {f"{doc_id}#01": f"About {subject}."}
    return chunk_contextual(doc, contexts)


def _query(
    qid: str, role: CallerRole, scope: Scope = "person", relevant: tuple[str, ...] = ("x",)
) -> GoldQuery:
    return GoldQuery(
        query_id=qid,
        query="Who writes design docs?",
        scope=scope,
        caller_id="m1",
        caller_role=role,
        subject_id=None,
        kind="strength",
        answer_fact_ids=("f",),
        relevant_doc_ids=relevant,
        hidden_doc_ids=(),
    )


def test_pick_one_per_scope_and_role_then_fill() -> None:
    qs = [
        _query("q1", "manager"),
        _query("q2", "manager"),
        _query("q3", "peer", relevant=()),  # not scorable
        _query("q4", "director"),
        _query("q5", "director", scope="topic"),
    ]
    assert [q.query_id for q in pick_queries(qs, n=3)] == ["q1", "q4", "q5"]
    assert [q.query_id for q in pick_queries(qs, n=4)] == ["q1", "q4", "q5", "q2"]


def test_same_ranking_matches_and_a_different_one_does_not(tmp_path: Path) -> None:
    db = lancedb.connect(tmp_path)
    chunks = _doc("i1-review-1", "i1", "I1 writes clear design docs.") + _doc(
        "i2-review-1", "i2", "I2 reviews code slowly."
    )
    build_table(db, chunks, "contextual", FakeTitan())
    q = _query("q1", "manager", relevant=("i1-review-1",))
    vector = embed(db, [q.query], FakeTitan())[0]
    twin = vector_search(db.open_table(table_name("contextual")), vector).limit(50).to_arrow()
    rows = [
        {"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], **{f: r[f] for f in ACL_FIELDS}}
        for r in twin.to_pylist()
    ]

    (same,) = spot_check(db, FakeKB(rows), "kb", TINY_ORG, [q], FakeTitan())
    assert same.same_docs and same.chunk_overlap == len(rows)

    (other,) = spot_check(db, FakeKB(rows[::-1]), "kb", TINY_ORG, [q], FakeTitan())
    assert not other.same_docs
    assert other.doc_overlap == 2  # same documents, different order
