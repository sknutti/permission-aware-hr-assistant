import hashlib
import io
import json
import math
from typing import TYPE_CHECKING, Any

import lancedb

from hr_synth.corpus import Acl
from retrieval.chunking import chunk_sentences, parse_doc
from retrieval.embed import DIMENSIONS, TITAN_V2, embed
from retrieval.index import SEARCH_COLUMN, build_table, table_name
from retrieval.lance import text_search, vector_search

if TYPE_CHECKING:
    from pathlib import Path


class FakeTitan:
    """Deterministic unit vectors from the text's hash; records every text it was sent."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def invoke_model(self, *, modelId: str, body: str) -> dict[str, Any]:
        assert modelId == TITAN_V2
        request = json.loads(body)
        assert request["dimensions"] == DIMENSIONS
        assert request["normalize"] is True
        text = request["inputText"]
        self.texts.append(text)
        seed = hashlib.sha256(text.encode()).digest()
        raw = [seed[i % len(seed)] - 127.5 for i in range(DIMENSIONS)]
        norm = math.sqrt(sum(x * x for x in raw))
        payload = {"embedding": [x / norm for x in raw], "inputTextTokenCount": 1}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


def _acl(doc_id: str, subject: str) -> Acl:
    return Acl(
        doc_id=doc_id,
        subject_employee_id=subject,
        author_id="m1",
        doc_type="review",
        visibility="manager_chain",
        org_unit="t1",
    )


SAM = parse_doc(
    "e1-review-1",
    "# Performance review: Sam Lee\n\nReference: CANARY-0000abcd\n\n"
    "Sam writes clear design docs. They are calm during incidents.\n",
    _acl("e1-review-1", "e1"),
)
ALEX = parse_doc(
    "e2-review-1",
    "# Performance review: Alex Kim\n\nReference: CANARY-1111abcd\n\n"
    "Alex reviews code slowly. They rarely speak up in planning.\n",
    _acl("e2-review-1", "e2"),
)


def test_embed_caches_by_text(tmp_path: Path) -> None:
    db = lancedb.connect(tmp_path)
    fake = FakeTitan()
    first = embed(db, ["a", "b", "a"], fake)
    assert sorted(fake.texts) == ["a", "b"]  # "a" sent once
    assert first[0] == first[2]
    assert len(first[0]) == DIMENSIONS

    again = FakeTitan()
    assert embed(db, ["b", "c"], again) == [first[1], embed(db, ["c"], again)[0]]
    assert again.texts == ["c"]  # only the new text, and only once


def test_table_has_chunks_acl_and_full_text_index(tmp_path: Path) -> None:
    db = lancedb.connect(tmp_path)
    chunks = chunk_sentences(SAM) + chunk_sentences(ALEX)
    assert build_table(db, chunks, "sentence", FakeTitan()) == 6

    table = db.open_table(table_name("sentence"))
    rows = table.to_arrow().to_pylist()
    assert {r["chunk_id"] for r in rows} == {c.chunk_id for c in chunks}
    assert {r["subject_employee_id"] for r in rows} == {"e1", "e2"}

    hits = text_search(table, "incident", SEARCH_COLUMN).limit(5).to_arrow().to_pylist()
    assert [h["chunk_id"] for h in hits] == ["e1-review-1#02"]


def test_prefiltered_vector_search_stays_inside_the_filter(tmp_path: Path) -> None:
    db = lancedb.connect(tmp_path)
    build_table(db, chunk_sentences(SAM) + chunk_sentences(ALEX), "sentence", FakeTitan())
    table = db.open_table(table_name("sentence"))
    query = embed(db, ["Sam writes clear design docs."], FakeTitan())[0]
    hits = (
        vector_search(table, query)
        .where("subject_employee_id IN ('e2')", prefilter=True)
        .limit(10)
        .to_arrow()
        .to_pylist()
    )
    assert hits
    assert {h["doc_id"] for h in hits} == {"e2-review-1"}
