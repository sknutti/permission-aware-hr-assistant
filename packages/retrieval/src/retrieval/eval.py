"""retrieval-eval: score every configuration of the LanceDB twin against the gold set.

The matrix is 3 chunkings x 2 searches (vector, hybrid) x rerank on/off x pre-filter on/off.
Each run retrieves CANDIDATES chunks, optionally reranks them with Cohere Rerank 3.5, then
collapses chunks to documents (first appearance wins) before scoring, so chunked and
whole-document runs are measured the same way.

Quality (queries with relevant documents only):
    recall@5, recall@10   share of the relevant documents in the top 5 / 10
    precision@5           share of the top 5 that are relevant (at most 0.2 for 1 relevant doc)
    MRR                   1 / rank of the first relevant document, averaged

Leaks (every query run): a document in the top 10 that the oracle denies to the caller.
    leak_queries          queries with at least one denied document in the top 10
    denied_at_10          denied documents in the top 10, averaged per query
With the pre-filter on, every leak got *through* the filter: subject_employee_id is coarser than
the oracle (a manager may see a report's review but not their HR note). That is the gap Phase 3's
after-retrieval check has to close.
"""

import json
from itertools import product
from statistics import mean
from typing import TYPE_CHECKING, Literal

from hr_synth.models import Frozen
from hr_synth.oracle import allowed
from retrieval.chunking import CHUNKINGS, Chunking
from retrieval.embed import embed
from retrieval.index import SEARCH_COLUMN, table_name
from retrieval.lance import hybrid_search, vector_search

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lancedb.db import DBConnection
    from lancedb.query import LanceQueryBuilder

    from hr_synth.corpus import Acl
    from hr_synth.models import Org
    from retrieval.embed import InvokeClient
    from retrieval.gold import GoldQuery
    from retrieval.rerank import Reranker

type Search = Literal["vector", "hybrid"]
SEARCHES: tuple[Search, ...] = ("vector", "hybrid")
CANDIDATES = 50  # chunks retrieved before rerank; under Cohere's 100-per-billed-query limit
LEAK_K = 10


class RunConfig(Frozen):
    chunking: Chunking
    search: Search
    rerank: bool
    prefilter: bool

    @property
    def name(self) -> str:
        return "/".join(
            [
                self.chunking,
                self.search,
                "rerank" if self.rerank else "no-rerank",
                "filter" if self.prefilter else "no-filter",
            ]
        )


CONFIGS: tuple[RunConfig, ...] = tuple(
    RunConfig(chunking=c, search=s, rerank=r, prefilter=f)
    for c, s, r, f in product(CHUNKINGS, SEARCHES, (False, True), (False, True))
)


class QueryRun(Frozen):
    query_id: str
    ranked_doc_ids: tuple[str, ...]
    denied_at_10: tuple[str, ...]


class ConfigScore(Frozen):
    config: RunConfig
    queries_run: int
    queries_scored: int
    recall_at_5: float
    recall_at_10: float
    precision_at_5: float
    mrr: float
    leak_queries: int
    denied_at_10: float
    runs: tuple[QueryRun, ...]


# --- metrics -------------------------------------------------------------------------------


def collapse(chunk_doc_ids: Sequence[str]) -> list[str]:
    """Documents in the order their first chunk appears."""
    return list(dict.fromkeys(chunk_doc_ids))


def recall_at(ranked: Sequence[str], relevant: Sequence[str], k: int) -> float:
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def precision_at(ranked: Sequence[str], relevant: Sequence[str], k: int) -> float:
    return len(set(ranked[:k]) & set(relevant)) / k


def reciprocal_rank(ranked: Sequence[str], relevant: Sequence[str]) -> float:
    wanted = set(relevant)
    return next((1 / (i + 1) for i, d in enumerate(ranked) if d in wanted), 0.0)


# --- retrieval -----------------------------------------------------------------------------


def subject_filter(org: Org, caller_id: str, acls: Sequence[Acl]) -> str:
    """The pre-filter: subjects with at least one document the caller may see (as Phase 3's
    OpenFGA ListObjects will produce). Coarser than the oracle on purpose."""
    caller = org.by_id()[caller_id]
    subjects = sorted({a.subject_employee_id for a in acls if allowed(org, caller, a)})
    return "subject_employee_id IN (" + ", ".join(f"'{s}'" for s in subjects) + ")"


def retrieve(
    builder: LanceQueryBuilder, where: str | None, reranker: Reranker | None, query: str
) -> list[str]:
    if where is not None:
        builder = builder.where(where, prefilter=True)
    rows = builder.limit(CANDIDATES).to_arrow().to_pylist()
    if reranker is not None:
        order = reranker.order(query, [str(r["search_text"]) for r in rows])
        rows = [rows[i] for i in order]
    return collapse([str(r["doc_id"]) for r in rows])


def run_config(
    db: DBConnection,
    config: RunConfig,
    queries: Sequence[GoldQuery],
    vectors: dict[str, list[float]],
    org: Org,
    acls: dict[str, Acl],
    reranker: Reranker | None,
) -> ConfigScore:
    table = db.open_table(table_name(config.chunking))
    by_id = org.by_id()
    runs: list[QueryRun] = []
    for q in queries:
        vector = vectors[q.query]
        builder = (
            vector_search(table, vector)
            if config.search == "vector"
            else hybrid_search(table, vector, q.query, SEARCH_COLUMN)
        )
        where = subject_filter(org, q.caller_id, list(acls.values())) if config.prefilter else None
        ranked = retrieve(builder, where, reranker if config.rerank else None, q.query)
        caller = by_id[q.caller_id]
        denied = tuple(d for d in ranked[:LEAK_K] if not allowed(org, caller, acls[d]))
        runs.append(
            QueryRun(query_id=q.query_id, ranked_doc_ids=tuple(ranked), denied_at_10=denied)
        )

    scored = [(q, r) for q, r in zip(queries, runs, strict=True) if q.relevant_doc_ids]

    def avg(metric: Callable[[GoldQuery, QueryRun], float]) -> float:
        return mean(metric(q, r) for q, r in scored) if scored else 0.0

    return ConfigScore(
        config=config,
        queries_run=len(runs),
        queries_scored=len(scored),
        recall_at_5=avg(lambda q, r: recall_at(r.ranked_doc_ids, q.relevant_doc_ids, 5)),
        recall_at_10=avg(lambda q, r: recall_at(r.ranked_doc_ids, q.relevant_doc_ids, 10)),
        precision_at_5=avg(lambda q, r: precision_at(r.ranked_doc_ids, q.relevant_doc_ids, 5)),
        mrr=avg(lambda q, r: reciprocal_rank(r.ranked_doc_ids, q.relevant_doc_ids)),
        leak_queries=sum(bool(r.denied_at_10) for r in runs),
        denied_at_10=mean(len(r.denied_at_10) for r in runs) if runs else 0.0,
        runs=tuple(runs),
    )


def run_eval(
    db: DBConnection,
    configs: Sequence[RunConfig],
    gold: Sequence[GoldQuery],
    org: Org,
    acls: dict[str, Acl],
    reranker: Reranker | None,
    *,
    rerank_all_queries: bool,
    embed_client: InvokeClient | None = None,
) -> list[ConfigScore]:
    """Reranked runs cover only the queries with relevant documents unless rerank_all_queries."""
    texts = [q.query for q in gold]
    vectors = dict(zip(texts, embed(db, texts, embed_client), strict=True))
    scores: list[ConfigScore] = []
    for config in configs:
        queries = gold
        if config.rerank:
            if reranker is None:
                raise ValueError(f"{config.name} needs a reranker")
            if not rerank_all_queries:
                queries = [q for q in gold if q.relevant_doc_ids]
        scores.append(run_config(db, config, queries, vectors, org, acls, reranker))
    return scores


# --- report --------------------------------------------------------------------------------


def markdown_table(scores: Sequence[ConfigScore]) -> str:
    head = (
        "| chunking | search | rerank | pre-filter | recall@5 | recall@10 | precision@5 | MRR "
        "| leak queries | denied@10 |\n|---|---|---|---|---|---|---|---|---|---|"
    )
    lines = [
        f"| {s.config.chunking} | {s.config.search} | {'yes' if s.config.rerank else 'no'} "
        f"| {'yes' if s.config.prefilter else 'no'} | {s.recall_at_5:.3f} | {s.recall_at_10:.3f} "
        f"| {s.precision_at_5:.3f} | {s.mrr:.3f} | {s.leak_queries}/{s.queries_run} "
        f"| {s.denied_at_10:.2f} |"
        for s in scores
    ]
    return "\n".join([head, *lines])


def to_json(scores: Sequence[ConfigScore]) -> str:
    return json.dumps([s.model_dump(mode="json") for s in scores], indent=2) + "\n"
