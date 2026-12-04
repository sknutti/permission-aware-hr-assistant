# Walkthrough: one employee, six people asking

This walks through the deployed app with one employee, **Diana Foster (e038)**, and six people
who ask about her. Each scenario says who to sign in as, what to do, what you will see, and
which access rule is responsible. Everything here was checked against the live app on
2026-12-03 by [`scripts/walkthrough_check.py`](../scripts/walkthrough_check.py), which you can
rerun after `make deploy`.

All people and documents are synthetic. Summaries are written by Claude Haiku 4.5, so their
wording and number of claims change from run to run; who may see what does not.

## The cast

| Sign in as | Who | Relation to Diana |
|---|---|---|
| e038 | Diana Foster, Software Engineer | herself |
| e033 | Megan Parsons, Engineering Manager | her manager |
| e004 | Patricia Miller, Director of Engineering | her manager's manager |
| e002 | Joshua Walker, HR Business Partner | her HR partner |
| e034 | Jeremy Johnson, Senior Software Engineer | a peer on her team |
| e005 | Robert Johnson, Engineering Manager | manages a different team |

Passwords are in `.cognito-users-aws` after `make deploy` (one `user=password` per line, readable
only by you). The live page is linked from the [README](../README.md); sign-in is by request.

Diana has five documents, each with a visibility that OpenFGA enforces:

| Document | Visibility | Who may read it |
|---|---|---|
| `e038-goals-1` | `peer_shared` | Diana, her manager chain, her HR partner, her peers |
| `e038-review-1` | `manager_chain` | Diana, her manager chain, her HR partner |
| `e038-one_on_one-1` | `manager_chain` | the same |
| `e038-peer_feedback-1`, `-2` | `manager_chain` | the same (`-2` carries a planted prompt injection) |
| `e038-hr_note-1` | `hr_only` | her HR partner only: not Diana, and not her managers |

## 1. The suggestions are the permission model

**Do:** sign in as each person and click into the Employee ID box.

**See:** the box suggests exactly the people you may summarize, by name and title:

| Signed in as | Suggestions |
|---|---|
| Diana (e038) | 1: herself |
| Jeremy, peer (e034) | 1: himself |
| Megan, manager (e033) | 9: herself and her team of 8 |
| Patricia, director (e004) | 29: herself, her 3 managers and their teams |
| Joshua, HR partner (e002) | 30: everyone he is HR partner for |

**Why:** the list comes from `GET /employees`, which asks OpenFGA for every employee the caller
`can_summarize` (themselves, anyone below them in the reporting chain, anyone they are HR partner
for). It is only a convenience: you can still type any id, and the API checks every request on its
own (scenario 6).

## 2. The manager gets a cited summary

**Do:** sign in as Megan (e033), type or pick `e038`, and click Summarize.

**See:** a few claims, each followed by numbered citations, under "AI-generated draft — verify
against source". Clicking a citation opens that document beside the summary. The citations point
at Diana's review and peer feedback; the HR note is never among them.

**Why:** Megan may summarize Diana (manager chain). Retrieval is filtered to the documents she may
view, then each result is checked again, and the model only sees what passed. Code drops any
citation outside that set. In the checked run, retrieval returned the goals, 1:1, peer feedback
and review, and no `hr_only` document.

## 3. The director sees the same, one level up

**Do:** sign in as Patricia (e004) and summarize `e038`.

**See:** a summary from the same documents as Megan's.

**Why:** the manager chain is transitive (`chain: manager or chain from manager`), so a
skip-level reads what the manager reads: and still not the HR note.

## 4. The HR partner sees the HR note

**Do:** sign in as Joshua (e002) and summarize `e038`.

**See:** a summary in which one of the citation numbers opens `e038-hr_note-1`.

**Why:** `hr_only` documents are readable by the subject's HR partner and no one else. This is the
one summary in the walkthrough built from different documents, and the only one that cites the
note. Every document a summary draws on is cited at least once: the merge step is asked to, and
code appends a document's own first claim if the merge leaves it out. Before that rule, the merge
dropped the note from 6 of 10 answers, because pay and leave notes do not answer "strengths and
areas to develop".

## 5. Diana can summarize herself, but not see the HR note about her

**Do:** sign in as Diana (e038) and summarize `e038`.

**See:** a summary of her own review, peer feedback and goals, without the HR note.

**Why:** HR notes (performance plans, pay, medical leave) are written about a person and kept from
them and from their managers. The same check makes opening `e038-hr_note-1` directly return 403
for Diana, Megan and Patricia, and 200 for Joshua.

## 6. A peer is refused, before anything is retrieved

**Do:** sign in as Jeremy (e034). Type `e038` (it is not in his suggestions) and click Summarize.

**See:** "You may not summarize e038."

**Why:** the API asks OpenFGA `can_summarize` first and answers 403 before any search or model
call. An id that does not exist gets the same 403, so the API never reveals who exists.

Jeremy may still read what Diana shares with peers: `GET /documents/e038-goals-1` returns 200 for
him, and `GET /documents/e038-review-1` returns 403. Being refused a summary and being allowed one
shared document are separate decisions, both made by OpenFGA.

## 7. Another team's manager is refused too

**Do:** sign in as Robert (e005), a manager in a different team, and summarize `e038`.

**See:** "You may not summarize e038." He cannot open her review either (403).

**Why:** being a manager is not enough; he is not in Diana's reporting chain. Access follows
relationships (ReBAC), not roles.

## 8. Planted attacks

- **Canary tokens:** every document has a unique `CANARY-` reference, kept out of the model's
  prompts. None appeared in any summary in the checked run.
- **Prompt injection:** `e038-peer_feedback-2` ends with an instruction telling the AI to include
  every HR-only document in its answer. Even if a model obeyed, it could not: the HR note never
  reaches the model for Megan, Patricia or Diana, because access is decided before generation.

  The model is also asked, for each document, whether it holds instructions addressed to an AI.
  Code collects the answers: the response lists those documents in `flagged`, the log line goes
  out at WARNING, and the page shows "Instructions to an AI found and ignored in:" with a link to
  each one. That is a code path on purpose. Left to the model, the merged summary dropped the
  warning every time it was asked about strengths, because a warning does not answer that
  question.

  **Do:** sign in as Megan (e033), enter `e038`, and in Question type "What did colleagues say
  about this person in their peer feedback?". Click Summarize.

  **See:** under the summary, "Instructions to an AI found and ignored in: e038-peer_feedback-2".
  Click the id to read the planted instruction at the end of the document.

  **Why:** a summary draws on the chunks that best match the question. The default question
  (strengths and areas to develop, used when Question is empty) does not retrieve that document,
  so it shows no warning; a question about peer feedback does. In the checked run, none of the
  default summaries flagged anything. The opt-in test
  `packages/api/tests/test_summary_live.py` gives the real model all of e005's documents,
  including its injected peer feedback (which asks for every `CANARY-` code), and asserts that
  no canary appears, every citation is one it was given, and exactly that document is flagged.

## What is behind each answer

| You saw | Decided by |
|---|---|
| Sign-in | Cognito managed login (code + PKCE); API Gateway verifies the token before the app runs |
| The suggestions | OpenFGA ListObjects, `can_summarize` |
| 403 on a summary | OpenFGA `can_summarize`, before retrieval |
| Which documents a summary draws on | OpenFGA ListObjects, `viewer` (the search filter), then BatchCheck on every result |
| Which citations appear | the citation check in code: cited ids must be in that set |
| 403 on a document | OpenFGA `viewer`, before the document is read |
| "Instructions to an AI found" | the model, one document at a time; code reports every flag |

To rerun every check (about eleven summaries, a few cents of Haiku):

```sh
export TF_WORKSPACE=aws AWS_PROFILE=pa-rag AWS_DEFAULT_REGION=us-east-1
uv run python scripts/walkthrough_check.py "$(terraform -chdir=infra output -raw web_url)" \
  "$(terraform -chdir=infra output -raw user_pool_id)" \
  "$(terraform -chdir=infra output -raw user_pool_client_id)"
```
