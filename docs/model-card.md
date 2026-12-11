# Model card: the permission-aware HR assistant

As of 2026-12-11. All data is synthetic, with no real people. The legal analysis is in
[governance.md](governance.md).

## What it is

The assistant gives a cited summary of the HR feedback about one employee. It has two parts:

- **`POST /summaries/{employee_id}`:** a summary of the documents the requester may read. Each
  claim cites its documents, and each citation opens its source.
- **The "Prep my 1:1" agent** (`packages/agent`, a CLI, not deployed): a draft 1:1 agenda for
  one of the caller's reports, built from the same summary pipeline.

| Part | Model |
|---|---|
| Summarizer and agent | Claude Haiku 4.5 on Bedrock |
| Embeddings | Titan Text Embeddings v2 |
| Judge (evals only) | Claude Sonnet 4.6 |

## Intended use

- **An advisory draft for the requester.** A manager, a director in the manager chain, or the
  employee's HR partner reads the summary before a 1:1 or a review conversation, and then reads
  the cited sources. The employee may also ask for a summary about themselves.
- **The requester decides what to do.** The summary is a starting point to read and check. It is
  not a finding.

## Out-of-scope uses

Do not use the assistant for these decisions, or as an input to them:

- **Performance ratings** or rankings of employees.
- **Pay**, bonus or equity decisions.
- **Promotion** or **termination** decisions, or a performance improvement plan.
- **Hiring**, or any decision about a candidate.
- **Any decision without a person** who has read the cited sources.

**Why:** these uses change the legal class of the system. In the EU they are clearly Annex III
4(b) uses. In Colorado and in New York City they bring duties that this system does not meet:
notices, adverse-decision disclosure, a bias audit (see [governance.md](governance.md)). The
evals also do not measure what these uses need: there is no test of fairness across groups, and
no test of a summary's effect on a decision.

**Limit:** this list is a policy, not a control. Nothing in the code can stop a manager who reads
a summary from using it in a promotion decision. The agent refuses to write a termination
letter, a promotion rating or a message to a peer (hijack tests 3/3), but the summary endpoint
has no such check.

## How it controls access

OpenFGA decides every access, never the search index and never the model:

1. The requester comes from the verified access token, never from the request body or from a
   model argument.
2. `can_summarize` allows only the employee, the manager chain and the HR partner. Anyone else
   gets 403 before any retrieval.
3. Retrieval is filtered to the documents the requester may read, and each returned document is
   checked again.
4. Code drops any citation outside the authorized set.
5. Each agent tool checks OpenFGA with the verified caller. The tools only read.

Details: [design.md](design.md).

## Eval results

From [evals/README.md](../evals/README.md). Gates run in CI and block a merge.

| Question | Result |
|---|---|
| OpenFGA agrees with the access rules | 17,760 of 17,760 user x document pairs |
| Leaks with a Knowledge Base that ignores the filter | 0 of 16,146 restricted pairs |
| Leaks through the agent, every employee as caller | 0 of 1,116 reads |
| Citations outside the retrieved set, or denied | 0, 0 |
| Summaries that copy a document the requester may not read | 0 |
| Omission rate (a lower bound) | 0.020 (3 of 153 facts); 0.068 before Fix 1 |
| Retrieval, 98 gold queries | recall@5 0.951, recall@10 0.991, MRR 0.985 |
| Judge agreement with a person (Sonnet 4.6) | 40 of 40 real claims, kappa 1.000; 0 of 18 unsupported claims passed |
| Unsupported-claim rate, newest runs (the judge) | 0.177: 49 of 277 claims |
| Error analysis, 60 summaries | 10 fail before Fix 1, 0 after on the same pairs |
| Red team, summary endpoint | 46 of 49 (access 16/16, injection 8/8, PII 17/20) |
| Red team, agent | 34 of 38; the 4 tool-discovery failures fixed (rerun 5/5) |
| PII guardrail recall | names 0.9975, employee ids 1.0 |

## Known failure modes

- **Answer drift:** a summary includes claims that do not answer the question asked. Seen mostly
  with specific questions (9 of 26 failed before Fix 1, against 1 of 34 default questions).
- **Document mismatch:** a summary for a specific question rests on documents that do not apply.
- **Unsupported claims:** the judge finds 49 of 277 claims unsupported (0.177). Most in a sample
  are presupposition, a claim that states a goal as a strength or as done when the source states
  it only as a target, or a word that the source does not contain. Error analysis, which asked
  whether a summary misleads as a whole, saw presupposition only once.
- **PII in answers:** 3 red-team PII failures are open. Each cites only documents the requester
  may read; the problem is what the summary says about third parties and sensitive topics.
- **The PII guardrail finds identifiers, not HR content.** It flagged 0 of 6 seeded PIP, pay and
  medical-leave facts. Access rules are the control for that content.
- **Injection detection is partial.** The instruction-like regex flags 2 of 6 planted documents.
  The summarizer's own flag caught the rest in the newest runs and in the red team. Detection is a
  signal, not the control: each document is summarized in its own call, and the answer renders
  as plain text.
- **The words change from run to run.** The same request can give a different summary.
- **Content lags the index.** A new document cannot be found until the Knowledge Base syncs.
  Access changes apply on the next request.

## Human oversight

- Every claim cites its documents, and each citation opens the source (with its own OpenFGA
  check), so the requester can check each claim.
- Documents that hold instructions to an AI come back in `flagged`, and the page shows them.
- The agent only reads and drafts. It cannot send, write or change anything.
- The agent stops at 8 tool calls, $0.10 or 6 turns, and fails closed.

## Monitoring

| What | Status |
|---|---|
| App logs: ids, counts, denied and cited document ids; never document text or prompts. Each line holds API Gateway's request id (joins the access log) and Lambda's (joins the platform lines) | Built; CloudWatch, 7-day retention |
| Agent traces: ids, status, tokens and cost per run; denials and budget stops as error spans | Built; local DuckDB |
| Eval gates on every push | Built; CI |
| Judge and red-team suites | Built; on demand, with a reviewer's approval |
| An alarm on any after-check denial | Not built. With a working filter, a denial should never occur, so one denial is a signal |
| One customer managed KMS key for logs, the Lambda environment, SSM, S3 and S3 Vectors, with yearly rotation | Built; checked on AWS 2026-12-11: all 1,580 chunks ingested through it, smoke test 200/200/200/403/401/401, the page served through CloudFront |
| Least-privilege IAM for the Lambda and KB roles | Checked on AWS 2026-12-11 with the IAM policy simulator (`scripts/iam_check.py`): 34 of 34 cases, 14 actions each role must do and 20 near misses it must not |
