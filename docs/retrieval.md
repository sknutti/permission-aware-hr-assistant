# Retrieval: what we measured and what we chose

Week 2 (2026-11-23 to 29). The question: which chunking, search mode, reranking and metadata
pre-filter should the HR assistant use? The numbers decide, measured on a local twin, then
checked against the Bedrock Knowledge Base the app will call.

## Recommendation

**Contextual sentence chunks, vector search, no rerank, the exact pre-filter, served by a
Bedrock Knowledge Base on S3 Vectors.** MRR 0.985 with 0 leaks on the twin; the KB returns the
same top-10 documents, in the same order, on all 10 spot-checks. Rerank and hybrid search add
cost and nothing measurable on this corpus.

The pre-filter is not the authorization. ACLs in the index are only as fresh as the last sync,
so Phase 3 re-checks every returned chunk against the access oracle before anything reaches the
model.

## Method

- **Corpus:** 296 synthetic HR documents (reviews, goals, 1:1 notes, peer feedback, HR notes) about
  a 60-person org, each with an ACL: subject, author, doc type, visibility, org unit.
- **Gold set:** 98 queries, each asked by a specific caller. 78 name a person ("What are Jill
  Rhodes's main strengths?"), 20 name no one ("Who stays calm during incidents?"). Each query
  lists the documents that answer it *and* the caller may see (`relevant`) and those that answer
  it but the caller may not (`hidden`). 68 queries have relevant documents and are scored; the
  other 30 should return nothing and test leaks.
- **Scoring:** per document. Chunks collapse to their document (first appearance wins), so chunked
  and whole-document runs are measured alike. recall@5/10, precision@5, MRR on the 68 scored
  queries; a *leak* is a top-10 document the oracle denies the caller, on every query.
- **Twin:** LanceDB, Titan Text Embeddings v2 (1024 dims), a BM25 index for hybrid (fused with
  RRF), Cohere Rerank 3.5 over the top 50. 36 runs: 3 chunkings x vector/hybrid x rerank on/off
  x 3 pre-filters. Full table: [`results/retrieval-eval.md`](../results/retrieval-eval.md).

Chunkings: **whole** (one chunk per document), **sentence** (a header chunk, then one per
sentence), **contextual** (each sentence prefixed with a Haiku 4.5 sentence situating it in its
document, as in Anthropic's Contextual Retrieval).

Pre-filters: **none**; **subject** (`subject_employee_id IN` the people the caller may see
anything about); **exact** (the access table as five OR-ed clauses of subject set x visibility
set, plus authorship; equal to the oracle on every user x document pair).

## Results

With the exact pre-filter (0 leaks in every run):

| chunking | search | rerank | recall@5 | precision@5 | MRR |
|---|---|---|---:|---:|---:|
| whole | vector | no | 0.890 | 0.318 | 0.846 |
| whole | hybrid | no | 0.937 | 0.353 | 0.892 |
| whole | vector | yes | 0.949 | 0.368 | 0.978 |
| sentence | vector | no | 0.951 | 0.371 | 0.938 |
| sentence | hybrid | no | 0.951 | 0.371 | 0.939 |
| **contextual** | **vector** | **no** | **0.951** | **0.371** | **0.985** |
| contextual | hybrid | no | 0.951 | 0.371 | 0.978 |
| contextual | vector | yes | 0.951 | 0.371 | 0.946 |

recall@5 tops out at 0.951 because 9 queries have more than 5 relevant documents, and
precision@5 at 0.371 because 43 have only one (precision@5 is then at most 0.2). MRR is what
separates the runs.

What the matrix says:

1. **Chunking matters most.** Without rerank, MRR climbs from 0.846 (whole documents) to 0.938
   (sentences) to 0.985 (contextual sentences). The contexts restore who and what a bare
   sentence is about.
2. **Rerank rescues whole documents and hurts contextual chunks.** Cohere lifts whole docs from
   0.846 to 0.978 (a tie with the winner, at $2 per 1,000 queries) but drops contextual chunks to
   0.946. Why is not yet investigated.
3. **Hybrid helps only where vectors struggle.** It lifts whole documents (0.846 to 0.892) and
   does nothing once chunks carry contexts.
4. **Filtering is not optional.** With no filter, 95 of 98 queries leak at least one document
   into the top 10. The subject filter still leaks on 45 to 48: a peer's shared goals admit every
   document about that peer, and a manager's filter admits their reports' HR-only notes. The
   exact filter leaks nothing, and also lifts quality (MRR 0.881 to 0.985), because the
   documents it removes would have outranked the right ones.

### The KB matches the twin

The KB ingests the same 1,580 contextual chunks (one S3 file per chunk, chunking `NONE`, the ACL
in a metadata sidecar) into the S3 Vectors index, embedded with the same model.

- **Filter operators** ([`results/kb-probe.md`](../results/kb-probe.md)): `equals`, `notEquals`,
  `in`, `notIn`, `andAll` and `orAll` are applied (every returned chunk satisfies the filter).
  `startsWith` and `stringContains` are refused with a `ValidationException`, not silently
  ignored. The exact filter, as an `orAll` of up to 5 clauses, returned 0 chunks the caller may
  not see for one caller of each of the six roles; where a caller sees fewer than 100 chunks,
  it returned every one of them.
- **Spot-checks** ([`results/kb-spotcheck.md`](../results/kb-spotcheck.md)): 10 gold queries
  (one per scope and caller role, then in gold order), the twin (vector, exact SQL filter) vs
  the KB (exact RetrievalFilter). 10 of 10 return the same top-10 documents in the same order,
  and the same top-10 chunks.
- **Hybrid:** `overrideSearchType: HYBRID` is refused (`ValidationException`), not silently
  downgraded to semantic.

## Caveats

- **"Hybrid didn't help on this corpus", not "hybrid doesn't help".** The corpus favours vector
  search: facts come from a few templates, contexts restate them in plain words, the queries are
  full questions written not to copy the fact text, and there are only 296 documents. Hybrid
  earns its place with exact identifiers (ticket or error codes), rare names and codenames,
  keyword-style queries ("PIP billing Q3"), large corpora of near-duplicates, and long unchunked
  documents (it did lift whole docs). Keyword-style queries were not tested.
- **If hybrid is needed later:** a KB on S3 Vectors can't do it, but S3 Vectors' own
  `QueryVectors` can (BM25 plus vector, fused with RRF, on ENHANCED indexes such as ours). The
  app would query the index directly and give up the KB's one-call Retrieve. The alternatives,
  a KB on Aurora pgvector or OpenSearch Serverless, are weighed in ADR-002.
- **Retrieve returns the context with the sentence.** With chunking `NONE` the file is the chunk,
  so citations would show the Haiku context too. Phase 4 should strip it (or store the bare
  sentence in metadata) before showing text to a user.
- **The pre-filter grows with the org.** Clauses list subject ids; a director or HR partner
  covering hundreds of people approaches S3 Vectors' 100 filter values per query. At that scale,
  filter on org unit or team, then rely on the after-retrieval check.
- **Synthetic, small and easy.** One seed, 98 queries, and an answer-ranked-first rate near 1.0
  leave little room to separate configurations; the ordering above is more trustworthy than the
  gaps.

## Reproduce

```sh
uv run retrieval index                 # LanceDB twin (Titan v2 embeddings, cached)
uv run retrieval eval                  # 36 runs -> results/retrieval-eval.md (rerank cached)
uv run retrieval kb-export             # contextual chunks + sidecars -> build/kb/contextual
# upload and ingest: see infra/README.md
KB=$(terraform -chdir=infra output -raw knowledge_base_id)
AWS_PROFILE=pa-rag uv run retrieval kb-probe --kb-id "$KB"       # -> results/kb-probe.md
AWS_PROFILE=pa-rag uv run retrieval kb-spotcheck --kb-id "$KB"   # -> results/kb-spotcheck.md
```
