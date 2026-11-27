"""Spot-check the KB against the twin: same chunks, same embedding model, same exact filter, so
both should return the same documents. Differences point at the KB's ingestion or its ANN search.

For each query:
    twin   LanceDB chunks_contextual, vector search, exact_sql pre-filter
    kb     Bedrock Retrieve, exact_filter

and compares the top-10 documents (chunks collapsed to documents, first appearance wins).
"""

from typing import TYPE_CHECKING

from hr_synth.models import Frozen
from retrieval.embed import embed
from retrieval.eval import LEAK_K, collapse, reciprocal_rank
from retrieval.filters import access_scope, exact_sql
from retrieval.index import table_name
from retrieval.kb import exact_filter, retrieve
from retrieval.lance import vector_search

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lancedb.db import DBConnection

    from hr_synth.models import Org
    from retrieval.embed import InvokeClient
    from retrieval.gold import GoldQuery
    from retrieval.kb import RetrieveClient

SPOT_CHECKS = 10
K = LEAK_K  # compare the top 10


class SpotCheck(Frozen):
    query_id: str
    caller_role: str
    scope: str
    twin_docs: tuple[str, ...]  # top K documents
    kb_docs: tuple[str, ...]
    chunk_overlap: int  # chunks in both top-K chunk lists
    twin_rr: float  # reciprocal rank of the first relevant document
    kb_rr: float

    @property
    def same_docs(self) -> bool:
        return self.twin_docs == self.kb_docs

    @property
    def doc_overlap(self) -> int:
        return len(set(self.twin_docs) & set(self.kb_docs))


def pick_queries(queries: Sequence[GoldQuery], n: int = SPOT_CHECKS) -> list[GoldQuery]:
    """The first scorable query for each (scope, caller role), then gold order up to n."""
    scorable = [q for q in queries if q.relevant_doc_ids]
    seen: set[tuple[str, str]] = set()
    picked: list[GoldQuery] = []
    for q in scorable:
        if (q.scope, q.caller_role) not in seen:
            seen.add((q.scope, q.caller_role))
            picked.append(q)
    picked = picked[:n]
    return picked + [q for q in scorable if q not in picked][: n - len(picked)]


def spot_check(
    db: DBConnection,
    client: RetrieveClient,
    kb_id: str,
    org: Org,
    queries: Sequence[GoldQuery],
    embed_client: InvokeClient | None = None,
) -> list[SpotCheck]:
    table = db.open_table(table_name("contextual"))
    vectors = embed(db, [q.query for q in queries], embed_client)  # cached from the eval
    checks: list[SpotCheck] = []
    for q, vector in zip(queries, vectors, strict=True):
        scope = access_scope(org, q.caller_id)
        rows = (
            vector_search(table, vector)
            .where(exact_sql(scope), prefilter=True)
            .limit(K * 5)
            .to_arrow()
            .to_pylist()
        )
        twin_chunks = [str(r["chunk_id"]) for r in rows]
        twin_docs = collapse([str(r["doc_id"]) for r in rows])
        hits = retrieve(client, kb_id, q.query, filter=exact_filter(scope), n=K * 5)
        kb_docs = collapse([h.doc_id for h in hits])
        checks.append(
            SpotCheck(
                query_id=q.query_id,
                caller_role=q.caller_role,
                scope=q.scope,
                twin_docs=tuple(twin_docs[:K]),
                kb_docs=tuple(kb_docs[:K]),
                chunk_overlap=len(set(twin_chunks[:K]) & {h.chunk_id for h in hits[:K]}),
                twin_rr=reciprocal_rank(twin_docs, q.relevant_doc_ids),
                kb_rr=reciprocal_rank(kb_docs, q.relevant_doc_ids),
            )
        )
    return checks


def markdown(checks: Sequence[SpotCheck]) -> str:
    lines = [
        f"| query | scope | caller | same top-{K} docs | doc overlap | chunk overlap | "
        "RR twin | RR KB |",
        "|---|---|---|---|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {c.query_id} | {c.scope} | {c.caller_role} | {'yes' if c.same_docs else 'no'} | "
        f"{c.doc_overlap}/{K} | {c.chunk_overlap}/{K} | {c.twin_rr:.3f} | {c.kb_rr:.3f} |"
        for c in checks
    ]
    same = sum(c.same_docs for c in checks)
    lines.append(f"\n{same} of {len(checks)} queries return the same top-{K} documents, in order.")
    return "\n".join(lines)
