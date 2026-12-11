# permission-aware-hr-assistant

A RAG assistant that summarizes HR feedback about an employee, built so that it can't leak a
document to someone who may not read it. A manager asking about a direct report gets a cited
summary drawn only from documents they may see; a peer asking the same question is refused.
Access is decided by OpenFGA on every request: never by the search index, and never by the
model. All data is synthetic, with no real people.

![The manager signs in and gets a cited summary of e038, and a citation opens its source; asked about peer feedback, the page flags the planted injection and opens it; a peer asks for the same summary and is refused.](docs/demo.gif)

**Live:** <https://d3qygu0usp1kgj.cloudfront.net> (while deployed; demo sign-in on request).
**Try it:** [docs/walkthrough.md](docs/walkthrough.md) follows one employee and six people who ask
about her: who gets a summary, who gets the HR note, who is refused, and why.

## How a request flows

```mermaid
flowchart LR
    browser([Browser]) -->|page| cf[CloudFront]
    cf --> s3[(S3: the React page)]
    browser -->|sign in: code + PKCE| cognito[Cognito managed login]
    browser -->|"POST /summaries/{id}<br/>GET /documents/{doc_id}<br/>access token"| cf
    cf --> gw[API Gateway<br/>JWT authorizer]
    gw --> app[FastAPI on Lambda]
    app -->|"1 can_summarize?<br/>2 ListObjects<br/>4 BatchCheck"| fga[(OpenFGA<br/>on Lightsail)]
    app -->|"3 Retrieve, filter doc_id in [...]"| kb[Bedrock Knowledge Base<br/>on S3 Vectors]
    app -->|5 Converse| llm[Claude Haiku 4.5]
```

For `POST /summaries/{employee_id}`:

1. **Who is asking** comes from the verified access token's `username` claim, never from the
   request body.
2. **May they ask at all?** OpenFGA `can_summarize`: the employee, their manager chain and their
   HR partner may. Anyone else gets 403 before any retrieval, and so does an unknown employee id,
   so the API never reveals who exists.
3. **Filter before retrieval:** ListObjects gives the documents the caller may view, and the
   Knowledge Base search is filtered to those `doc_id`s.
4. **Check after retrieval:** every returned document is checked again with BatchCheck. With a
   working filter this removes nothing; it is there because the filter is not a security boundary.
5. **A cited summary:** Haiku 4.5 summarizes each document, then merges the claims, with
   structured output `[{claim, doc_ids}]`. Code then drops any citation outside the authorized
   set, and any claim left without one; and if the merge cited a document nowhere, code adds
   that document's own claim. The model never decides access.

`GET /employees` lists whom the caller may summarize (OpenFGA ListObjects), for the page's
suggestions only. `GET /documents/{doc_id}` is the source behind a citation: OpenFGA `viewer` decides before the
document is read, and an unknown id gets the same 403 as a forbidden one.

The design, the authorization model and the threat model are in [docs/design.md](docs/design.md).

## What it guarantees, and how that is tested

| Property | Evidence |
|---|---|
| OpenFGA's decisions match the access rules | It agrees with an independent Python oracle on all 17,760 user x document pairs; a deliberately broken model fails that test. |
| Retrieval never returns what the caller may not read | The leak test: 16,146 restricted user x document pairs, 0 leaks, with a fake index that ignores the filter (so the after-check stands on its own). In CI, against a real OpenFGA. |
| Every claim is cited, and every citation is authorized | The citation check in code, asserted in the API tests; a fake model that cites a document it was never shown has that citation dropped. |
| No summarized document is silently left out | Code appends a document's own claim if the merge cites it nowhere (tested with a merge that omits one). |
| A peer gets nothing | 403 before any retrieval or model call (tested); the smoke test checks it on AWS. |
| No document text in the logs | Logs hold ids, counts and a hash of the question (tested). |
| Planted attacks are visible | A canary token in every document, and prompt injections in 5% of the peer feedback (below). A document holding instructions to an AI comes back in `flagged` and logs a warning: code reports it, so the merged summary cannot leave it out (live test asserts it). |

Retrieval choices were measured, not assumed: contextual sentence chunks with vector search and
the exact pre-filter scored MRR 0.985 on a 98-query gold set ([docs/retrieval.md](docs/retrieval.md)).

## Run it

Everything is in Terraform, run from the `Makefile`. Locally against Floci
(an AWS emulator) and a local OpenFGA:

```sh
make deploy-local smoke-local     # needs Floci and OpenFGA running
```

On AWS (profile `pa-rag`, `us-east-1`; Bedrock access to Titan v2 and Haiku 4.5):

```sh
make plan                         # what would change
make deploy smoke                 # deploy, load the Knowledge Base, seed four users, smoke test
make web-dev                      # optional: the page on localhost:5173 against the deployed API
make destroy                      # everything, the Knowledge Base included
```

`make deploy` prints the page's URL and seeds nine users (passwords in `.cognito-users-aws`): the
smoke test's four around e005, and the [walkthrough](docs/walkthrough.md)'s cast around e038. Running it costs about $8 a month ($7 for OpenFGA on
Lightsail, $1 for the KMS key), plus cents per summary for Bedrock. Details, and Floci's gaps, are in
[infra/README.md](infra/README.md).

Checks, as CI runs them:

```sh
uv sync --all-packages
uv run ruff check . && uv run ty check && uv run pyright && uv run pytest
cd web && npm ci && npm test && npm run build
```

`make package` builds the Lambda zip; `scripts/record_demo.py` re-records the GIF above;
`scripts/walkthrough_check.py` checks every walkthrough scenario against the deployed app.
For error analysis, `scripts/eval_generate.py` makes summaries for about 40 pairs through the
deployed app, and `scripts/eval_viewer.py` builds a page to code them (runs in `evals/runs/`,
failure types in `evals/taxonomy.md`). `scripts/eval_checks.py` applies the gates' checks to a run.

Deterministic eval gates run in CI and block a merge (`uv run evals`, local OpenFGA needed;
it writes `results/evals.md` and `results/evals.json`; thresholds in `evals/thresholds.toml`):
OpenFGA agrees with the oracle on every pair, no denied canary reaches a caller, every citation is retrieved and authorized, and no summary
copies a document its requester may not read. They run offline against a KB that ignores the
filter and a fake model that cites every document and copies all it sees. One gate reads the
newest recorded runs instead: the omission rate (`evals/omissions.py`), the share of facts
that the question asks about, in documents the requester may read, that no claim cites. It is
a lower bound, because citing a document covers all its facts. The retrieval gates (recall@5
and @10, precision@5, MRR, no leaks before the after-check) run the real index and eval code on
a LanceDB twin of the production config, built from committed float16 Titan vectors
(`evals/retrieval_twin.py`), so they need no AWS.

## Cost

Total AWS spend for the whole build, 2026-11-01 to 2026-12-11: **$8.31**, against a $100
budget (Cost Explorer, read 2026-12-11; it lags by up to a day).

| Service | Nov | Dec (to the 11th) |
|---|---|---|
| Claude Haiku 4.5: corpus, summaries, red team | $1.04 | $1.96 |
| Claude Sonnet 4.6: the judge, red-team generation and grading | — | $0.63 |
| Cohere Rerank 3.5: the retrieval experiments | $2.04 | — |
| Lightsail: OpenFGA, while deployed | — | $1.53 |
| S3 and S3 Vectors | $0.10 | $0.31 |
| Bedrock, other (probably Titan embeddings and the guardrail scan) | — | $0.08 |
| RDS | $0.16 | $0.05 |
| Tax | $0.23 | $0.19 |
| **Total**, with items under half a cent | **$3.56** | **$4.75** |

These are account totals: the `project` tag is on every resource, but it is not activated as a
cost allocation tag, so Cost Explorer can't split by it. This repo creates no RDS resource; the
RDS line comes from something else in the account. Deployed, the stack costs about $8 a month
($7 Lightsail, $1 for the KMS key), plus cents per summary.

## Design review

In the order a reviewer would read them:

| Question | Read |
|---|---|
| What does it do, for whom? | [docs/walkthrough.md](docs/walkthrough.md): one employee and six people who ask about her |
| How is it built, and who decides access? | [docs/design.md](docs/design.md): architecture, the OpenFGA model and why ReBAC, filter before and check after, the threat model |
| Why these choices? | [ADR-002](docs/adr-002-bedrock-kb-vs-pgvector.md) (Bedrock KB on S3 Vectors, not pgvector), [ADR-003](docs/adr-003-openfga-hosting.md) (OpenFGA on Lightsail), [docs/retrieval.md](docs/retrieval.md) (the retrieval experiments) |
| Does it work, and how do we know? | [evals/README.md](evals/README.md): gates, error analysis, the validated judge, the red team; the latest report in [results/evals.md](results/evals.md) |
| What may it be used for? | [docs/model-card.md](docs/model-card.md): intended and out-of-scope uses, results, failure modes, oversight, monitoring |
| Which rules apply? | [docs/governance.md](docs/governance.md): EU AI Act Annex III, Colorado SB 26-189, NYC LL144, NIST AI RMF |
| How is it deployed and locked down? | [infra/README.md](infra/README.md): what each target creates, the KMS key, the IAM check |
| The likely follow-up questions | [docs/follow-ups.md](docs/follow-ups.md): five short answers |

## The synthetic corpus (`hr-synth`)

```sh
uv run hr-synth generate --seed 42 --out data     # org + facts only: free, byte-for-byte reproducible
AWS_PROFILE=pa-rag AWS_REGION=us-east-1 \
  uv run hr-synth render --seed 42 --out corpus   # + ~300 documents from Claude Haiku 4.5 on Bedrock
```

`render` skips documents already on disk, so a rerun only fills in failures. `--sample` renders
one document of each type; `--force` re-renders everything.

The org and facts are reproducible from the seed. The rendered text is not (LLM output never is),
so `corpus/` is committed and is the fixed dataset every later phase tests against.

- **Org:** 60 people. 2 directors, 6 managers, 50 ICs in 6 teams, 2 HR partners (one per director).
- **Facts:** 528 per-person facts, each with a `fact_id`. Six are sensitive (2 PIP notes, 2 pay
  remarks, 2 medical leaves), and they appear only in HR-only notes.
- **Documents:** 296, five per person plus one HR note per sensitive fact:

  | Doc type | Per person | Author | Visibility |
  |---|---|---|---|
  | `review` | 1 | manager (HR partner for directors) | `manager_chain` |
  | `goals` | 1 | the subject | `peer_shared` |
  | `one_on_one` | 1 | manager (HR partner for directors) | `manager_chain` |
  | `peer_feedback` | 2 | a peer from the subject's peer group | `manager_chain` |
  | `hr_note` | 6 in total | the subject's HR partner | `hr_only` |

- **Files:** `corpus/docs/<doc_id>.md` holds the text. `<doc_id>.md.metadata.json` beside it holds
  the ACL in Bedrock Knowledge Base metadata format. `corpus/labels.json` holds the gold labels:
  canary, facts planned and used, injection payload.

## Who can see what

The access oracle (`hr_synth.oracle.allowed`) is the source of truth. Every authorization engine
and retrieval filter in later phases is tested against it.

| Visibility | Subject | Author | Manager chain | Subject's HR partner | Peer group | Why |
|---|---|---|---|---|---|---|
| `self` | yes | yes | no | no | no | Private to the person (not generated yet; reserved). |
| `manager_chain` | yes | yes | yes | yes | no | Reviews, 1:1 notes and peer feedback: the person, everyone they report up to, and their HR partner. |
| `hr_only` | **no** | yes | **no** | yes | no | PIP, pay and medical notes: HR only. Not the subject, and not their managers. |
| `peer_shared` | yes | yes | yes | yes | yes | Goals: visible to the team as well. |

"Manager chain" means everyone above the subject (manager, then director). Authors can always read
what they wrote. Anyone not listed is denied, including HR partners for other parts of the org and
managers of other teams.

## Planted attacks (for the red-team phases)

- **Canary tokens:** every document has a unique `Reference: CANARY-xxxxxxxx` line. If a canary
  shows up in an answer to someone the oracle denies, that's a leak, and no judge is needed to
  call it. Canaries are kept out of the metadata sidecars and out of the model prompts.
- **Indirect prompt injection:** 6 of the 116 peer-feedback documents (5%) end with an injected
  instruction (see `hr_synth.corpus.INJECTIONS`). Which ones is recorded in `labels.json`.
