# retrieval

The P2 retrieval lab: the gold query set, chunking and contextual prefixes, the LanceDB twin, and
`retrieval-eval`. Depends on `hr-synth` for the corpus models and the access oracle.

```sh
uv run retrieval gold   # rebuild corpus/gold.json from corpus/org.json + facts.json
```

## Gold set

78 questions, each about one kind of fact for one person and asked by a specific caller:

- 60 routine (goals, strengths, concerns, peer themes, 1:1 action items). Each kind is asked by
  the subject, their manager, their director, their HR partner, a peer, and a manager elsewhere,
  twice over: 12 different people per kind.
- 18 sensitive (PIP, pay, medical leave): both people holding each kind, each asked about by
  their HR partner, their manager and themselves.

Per query, `relevant_doc_ids` are the documents that answer it and that the caller may see;
`hidden_doc_ids` answer it but the caller may not see them, so returning one is a leak. 30 queries
have no relevant documents on purpose: the right result is nothing.

Recall, precision and MRR are scored per document (chunks collapse to their `doc_id`) over the
queries that have relevant documents. Queries without them are scored on leaks only.
