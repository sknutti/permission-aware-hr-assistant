"""The local LanceDB twin: one table per chunking, with the ACL as columns and a BM25 index.

    chunks_whole, chunks_sentence, chunks_contextual

Each row is a chunk: its ids, the text shown to a reader, the text that was embedded and
full-text indexed (search_text: the context plus the chunk, for contextual), its Titan v2
vector, and the document's ACL fields, so a metadata filter can run before scoring.
"""

from typing import TYPE_CHECKING

import lancedb
import pyarrow as pa
from lancedb.index import FTS

from retrieval.chunking import chunk_corpus, load_corpus
from retrieval.contextual import load_contexts
from retrieval.embed import DIMENSIONS, embed
from retrieval.lance import create_table

if TYPE_CHECKING:
    from pathlib import Path

    from lancedb.db import DBConnection

    from retrieval.chunking import Chunk, Chunking
    from retrieval.embed import InvokeClient

SEARCH_COLUMN = "search_text"  # BM25 (English stemming, stop words removed)
ACL_FIELDS = ("subject_employee_id", "author_id", "doc_type", "visibility", "org_unit")
SCHEMA = pa.schema(
    [
        ("chunk_id", pa.string()),
        ("doc_id", pa.string()),
        ("text", pa.string()),
        ("search_text", pa.string()),
        ("vector", pa.list_(pa.float32(), DIMENSIONS)),
        *((field, pa.string()) for field in ACL_FIELDS),
    ]
)


def table_name(how: Chunking) -> str:
    return f"chunks_{how}"


def rows(chunks: list[Chunk], vectors: list[list[float]]) -> pa.Table:
    records = [
        {
            "chunk_id": c.chunk_id,
            "doc_id": c.doc_id,
            "text": c.text,
            "search_text": c.search_text,
            "vector": v,
            **{field: getattr(c.acl, field) for field in ACL_FIELDS},
        }
        for c, v in zip(chunks, vectors, strict=True)
    ]
    return pa.Table.from_pylist(records, schema=SCHEMA)


def build_table(
    db: DBConnection, chunks: list[Chunk], how: Chunking, client: InvokeClient | None = None
) -> int:
    """(Re)create one chunking's table with its full-text index. Returns the row count."""
    vectors = embed(db, [c.search_text for c in chunks], client)
    table = create_table(db, table_name(how), rows(chunks, vectors), overwrite=True)
    table.create_index(SEARCH_COLUMN, config=FTS(stem=True, remove_stop_words=True), replace=True)
    return table.count_rows()


def build_index(
    corpus: Path, db_path: Path, hows: list[Chunking], client: InvokeClient | None = None
) -> dict[Chunking, int]:
    docs = load_corpus(corpus)
    contexts = load_contexts(corpus / "contexts.json")
    db = lancedb.connect(db_path)
    return {how: build_table(db, chunk_corpus(docs, how, contexts), how, client) for how in hows}
