from pathlib import Path

import pytest

from hr_synth.corpus import Acl
from retrieval.chunking import (
    SourceDoc,
    chunk_contextual,
    chunk_corpus,
    chunk_sentences,
    chunk_whole,
    load_corpus,
    parse_doc,
    sentences,
)

CORPUS = Path(__file__).resolve().parents[3] / "corpus"
ACL = Acl(
    doc_id="x-review-1",
    subject_employee_id="x",
    author_id="m",
    doc_type="review",
    visibility="manager_chain",
    org_unit="t1",
)
MD = """# Performance review: Sam Lee

Reference: CANARY-0000abcd

Sam writes clear docs. They are calm in incidents!

Is review speed a concern? Reviews often take three days.
"""


@pytest.fixture(scope="module")
def docs() -> list[SourceDoc]:
    return load_corpus(CORPUS)


def test_parse_splits_header_from_body() -> None:
    doc = parse_doc("x-review-1", MD, ACL)
    assert doc.title == "# Performance review: Sam Lee"
    assert doc.reference == "Reference: CANARY-0000abcd"
    assert doc.text == MD
    assert "CANARY-" not in doc.without_canary


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("Reference: CANARY-1\n\nbody", id="no-title"),
        pytest.param("# T\n\nbody\n\nmore", id="no-reference"),
        pytest.param("# T\n\nReference: CANARY-1", id="no-body"),
    ],
)
def test_parse_rejects_other_shapes(bad: str) -> None:
    with pytest.raises(ValueError, match="expected"):
        parse_doc("x", bad, ACL)


def test_sentences() -> None:
    assert sentences(parse_doc("x", MD, ACL).body) == [
        "Sam writes clear docs.",
        "They are calm in incidents!",
        "Is review speed a concern?",
        "Reviews often take three days.",
    ]


def test_whole_is_the_file_and_sentence_starts_with_the_header() -> None:
    doc = parse_doc("x-review-1", MD, ACL)
    (whole,) = chunk_whole(doc)
    assert whole.text == MD
    chunks = chunk_sentences(doc)
    assert [c.chunk_id for c in chunks] == [f"x-review-1#{i:02d}" for i in range(5)]
    assert chunks[0].text == "# Performance review: Sam Lee\n\nReference: CANARY-0000abcd"
    assert all(c.acl == ACL and c.doc_id == "x-review-1" for c in chunks)


def test_contextual_prefixes_every_sentence_but_not_the_header() -> None:
    doc = parse_doc("x-review-1", MD, ACL)
    contexts = {f"x-review-1#{i:02d}": f"ctx {i}" for i in range(1, 5)}
    chunks = chunk_contextual(doc, contexts)
    assert chunks[0].context is None
    assert chunks[0].search_text == chunks[0].text
    assert chunks[1].search_text == "ctx 1\n\nSam writes clear docs."
    with pytest.raises(KeyError, match="contexts"):
        chunk_contextual(doc, {"x-review-1#01": "only one"})


def test_corpus_loads_with_its_acls(docs: list[SourceDoc]) -> None:
    assert len(docs) == 296
    assert all(d.acl.doc_id == d.doc_id for d in docs)


def test_sentence_chunks_keep_every_word_and_one_canary(docs: list[SourceDoc]) -> None:
    for doc in docs:
        chunks = chunk_sentences(doc)
        assert " ".join(c.text for c in chunks[1:]).split() == doc.body.split()
        canary = doc.reference.removeprefix("Reference: ")  # an injection may say "CANARY-" too
        assert [c.chunk_id for c in chunks if canary in c.text] == [f"{doc.doc_id}#00"]
    assert len(chunk_corpus(docs, "sentence")) == 296 + 1284


def test_contextual_needs_contexts(docs: list[SourceDoc]) -> None:
    with pytest.raises(ValueError, match="contexts"):
        chunk_corpus(docs, "contextual")
