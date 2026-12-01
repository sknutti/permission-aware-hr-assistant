# ADR-002: Bedrock Knowledge Base on S3 Vectors, not Aurora pgvector

- **Status:** accepted
- **Date:** 2026-12-01
- **Related:** [`docs/retrieval.md`](retrieval.md) (Week 2 measurements), `packages/retrieval/src/retrieval/secure.py` (the retrieval flow)

## Decision

Keep the Bedrock Knowledge Base on S3 Vectors as the retrieval store. Authorization stays outside
it: OpenFGA decides which documents a caller may see, the KB is filtered on `doc_id`, and every
returned document is re-checked. Aurora PostgreSQL with pgvector and row-level security (RLS) was
the serious alternative. It would give exact filtering in one SQL query, but it costs us a VPC,
our own ingestion and a second copy of the permission graph. At 296 documents and 60 people, none
of its advantages is one we need.

## Context

The assistant summarizes HR documents for a caller and must never retrieve one they may not see.
Week 2 settled *how* to retrieve: contextual sentence chunks, vector search, no rerank (MRR 0.985,
0 leaks with an exact pre-filter). Week 3 settled *who decides access*: OpenFGA, which agrees with
the access oracle on all 17,760 user x document pairs. The open question is where the vectors
live, and whether the store should enforce permissions itself.

The retrieval flow now in place:

1. OpenFGA `ListObjects`: every document the caller may view (12 to 148 here).
2. KB `Retrieve` with `doc_id in [...]`, one call per 100 ids (S3 Vectors takes at most 100
   filter values a query), merged by score.
3. OpenFGA `BatchCheck` on every returned document, at higher consistency. This is the
   authorization; anything that fails is dropped and reported.

Because step 2 filters on `doc_id`, the ACL fields stored beside each chunk in the KB are not
trusted for access. That changes the usual weak point of a KB, covered below.

## Options

| | **Bedrock KB on S3 Vectors** (chosen) | **Aurora pgvector + RLS, queried directly** | **Bedrock KB on Aurora pgvector** |
|---|---|---|---|
| Permission filter | `doc_id in` from OpenFGA, at most 100 values a call | Exact, in SQL, in the same query | Same as S3 Vectors: KB `RetrievalFilter` only |
| Freshness of access | Immediate: OpenFGA is read on every query | Immediate only if the ACLs live in Postgres | Immediate (same as chosen) |
| Hybrid search | Not through Retrieve (`HYBRID` refused) | One query: `tsvector` + vector | AWS lists RDS stores as hybrid-capable (not tested) |
| Ingestion | KB sync from S3: embeds and indexes changed files | Ours to build: embed, upsert, delete | KB sync |
| Network | None | VPC, subnets, security groups, Secrets Manager | VPC for the cluster; KB uses the RDS Data API |
| Rerank | One parameter on Retrieve | Separate `Rerank` call | One parameter on Retrieve |
| Cost at this size | Under $1/month (storage and queries) | ~$0 paused; ~$45/month at 0.5 ACU always on | Same as pgvector |

OpenSearch Serverless was ruled out on cost: ~$175 to $350/month for the smallest classic
collection, for a 296-document corpus.

## What the KB does for us

- **Sync instead of an ingestion pipeline.** We upload pre-chunked files with a metadata
  sidecar and start an ingestion job; the KB embeds them with Titan v2 and writes the vectors.
  Changed and deleted files are handled by the next sync. Nothing starts a sync on its own:
  the KB has no schedule and does not watch the bucket. Today we run `StartIngestionJob` by
  hand. In Week 4 the app calls `IngestKnowledgeBaseDocuments` when it writes a document, so
  that one document is indexed without a full scan.
- **One Retrieve API** with metadata filters and optional rerank. The six filter operators we
  need (`equals`, `notEquals`, `in`, `notIn`, `andAll`, `orAll`) are applied exactly; the two
  S3 Vectors does not support (`startsWith`, `stringContains`) are refused with an error, not
  ignored ([`results/kb-probe.md`](../results/kb-probe.md)).
- **IAM and CloudTrail** on every call, with no network to manage.
- **A swappable store.** The app calls Retrieve; moving to another vector store is a KB change,
  not an app change.

What we don't use: the KB's parsing and chunking. We chunk locally (chunking `NONE`) so the local
twin and the KB index identical chunks.

## The KB's limits, and how the design handles them

- **100 filter values a query.** Handled by splitting: callers who see more than 100 documents
  take one Retrieve per 100 (2 calls for the 4 widest callers here). Retrieve calls grow
  linearly with what the caller can see.
- **No joins.** The KB cannot evaluate "documents about people in my reporting chain". So the
  relationship logic runs in OpenFGA and reaches the KB as a flat list of ids.
- **ACL metadata is only as fresh as the last sync.** This is the classic KB weakness, and the
  `doc_id` filter removes it from the authorization path. A manager change or a revoked share
  is an OpenFGA tuple change, read on the very next query; the stale ACL copy in the index is
  never consulted. The after-check also catches access revoked between `ListObjects` and the
  answer (tested: `test_access_revoked_mid_query_is_caught`).
- **What sync lag still affects is content.** A new document is not retrievable until a sync
  or a per-document ingest is triggered. A deleted document stays in the index until then, though OpenFGA stops returning it once
  its tuples are removed.
- **No hybrid search through Retrieve.** On this corpus hybrid added nothing once chunks carried
  contexts. If it is needed later, S3 Vectors' own `QueryVectors` does BM25 plus vector fused
  with RRF on our index, at the cost of the KB's one-call Retrieve.
- **No documented cap on `andAll` or `orAll`** beyond a minimum of 2 conditions (the plan
  assumed 5; the API reference states no maximum). We no longer depend on either for access.

## What pgvector with RLS would buy, and what it would cost

It would buy:

- **Exact filtering in the query.** `WHERE doc_id = ANY($1)`, or an RLS policy over a
  permissions table, with no 100-value limit and one round trip.
- **Hybrid search in one query**, with control over the weighting.
- **Transactional consistency** between a document, its ACL and its vectors.

It would cost:

- **A second copy of the permission graph.** RLS can only enforce what Postgres knows. The
  transitive manager chain would need a closure table or a recursive query, kept in step with
  OpenFGA. That is a second source of truth, which is exactly the staleness problem we just
  removed. Without it, RLS adds nothing over passing OpenFGA's id list into the query.
- **Ingestion we build and own:** embedding, upserts, deletes and retries.
- **A VPC, subnets, security groups and a Secrets Manager secret**, plus calling rerank ourselves.
- **Cold starts if paused.** Aurora Serverless v2 resumes from 0 ACUs in about 15 seconds (30+
  after a day paused). Whether a KB-backed cluster pauses cleanly is not documented; one
  community test reports the first request after a pause fails and later ones succeed.

## Consequences

- Access decisions have one source of truth, OpenFGA, and the leak test in CI proves the flow:
  16,146 restricted pairs, 0 leaks, including a KB that ignores the filter entirely.
- Each query makes 1 `ListObjects`, ceil(visible / 100) `Retrieve` calls and 1 `BatchCheck`.
  The cost is fine at 148 visible documents and would not be at 10,000.
- `ListObjects` returns at most 1,000 results within a 3-second deadline on our server
  defaults. `list_viewable` fails loudly at the cap instead of silently truncating.

## What would change this decision

- **Callers who can see thousands of documents** (an HR partner across a large org). Ten or
  more Retrieve calls a query, and `ListObjects` near its cap. Then filter on a coarser key the
  KB can hold (org unit, team), rely on the after-check, or move to a store that takes the id
  list in one query.
- **Content that changes faster than a sync cycle**, where a new note must be retrievable
  within seconds.
- **Hybrid search winning** on real data, with keyword-style queries, identifiers or codenames.
  First try S3 Vectors `QueryVectors` directly; pgvector only if that falls short.
- **A requirement for transactional writes** across a document, its ACL and its vectors.

Not a trigger anymore: ACLs that change hourly. With the `doc_id` filter they are read live
from OpenFGA, whatever the index holds.

## Sources

- [RetrievalFilter API reference](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_RetrievalFilter.html): `andAll` and `orAll` take a minimum of 2 items; no maximum is stated.
- [S3 Vectors metadata filtering](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-metadata-filtering.html) and [limitations](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-limitations.html): 100 filter values per query.
- [Aurora Serverless v2 auto-pause](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora-serverless-v2-auto-pause.html): resume times and minimum pause delay.
- [Community test of a KB on a paused Aurora cluster](https://qiita.com/hayao_k/items/ff5482c5abc513e6f0b7) (anecdotal).
- [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/): lists a Retrieve price ($1 per 1,000 calls) only for the Managed Knowledge Base tier; none for a KB on your own vector store. Checked 2026-12-01; confirm on the bill.
