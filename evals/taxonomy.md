# Failure taxonomy

Failure types in the summaries of the deployed assistant, from error analysis: Scott coded each
output pass or fail with a note (open coding), then grouped the fail notes into types (axial
coding). A type comes from the notes, not from a list made before the reading.

**Status:** first draft, from one run. It is not complete: the last 13 outputs coded gave two new
types (presupposition, document mismatch). The next run tests it (see [Next](#next)).

## Source

| | |
|---|---|
| Run | [`runs/2026-12-08`](runs/2026-12-08/): 40 outputs from `scripts/eval_generate.py`, Haiku 4.5, the deployed API |
| Notes | [`runs/2026-12-08/notes.json`](runs/2026-12-08/notes.json), coded in `scripts/eval_viewer.py` |
| Pass rule | The requester could use this summary as a draft and not be misled. |
| Result | 34 pass, 6 fail |

| Question | Outputs | Fail |
|---|---|---|
| Default question | 30 | 1 |
| A specific question | 10 | 5 |

## Failure types

| Type | Outputs | Count | Stage |
|---|---|---|---|
| [Answer drift](#answer-drift) | 03, 07, 11, 15 | 4 | Retrieval and the model |
| [Document mismatch](#document-mismatch) | 35 | 1 | The model, under the merge's coverage rule |
| [Presupposition](#presupposition) | 32 | 1 | The model |

### Answer drift

**Definition:** the summary, or the documents returned for it, do not apply to the requester's
question.

**Code as this when** a claim or a retrieved document answers a different question than the one
asked. A default question ("summarize this person") cannot drift.

| Output | Requester | Question | Note |
|---|---|---|---|
| 03 | manager | What concerns have been raised about this person? | There are summary items that are not specific to the user's question |
| 07 | manager | How are they doing against their goals? | This item contains summaries that do not apply to the user's question. |
| 11 | director | What did colleagues say about this person in their peer feedback? | The documents returned include a performance review when the user asked about this person and their peer feedback. |
| 15 | director | What should I know before their next 1:1? | The list of summaries includes peer feedback and a performance review when the user asked about preparing for the next 1:1 |

**Stage:** two causes.

- Retrieval (11, 15): the top 10 chunks for one subject come from all of the subject's
  documents. Nothing ranks a review below peer feedback for a peer-feedback question.
- The model (03, 07): the map step writes claims for each document, and the merge keeps them.
  Neither step drops a claim that does not answer the question. The merge rule "every document
  id given must be cited" works against such a drop.

4 of the 10 outputs with a specific question have this failure, and so it is the first type to fix.

### Document mismatch

**Definition:** a summary references document chunks that were not returned.

**Code as this when** a claim cites a document, but the chunks retrieved for that document hold
no content: only chunk `#00`, the header (title and reference code). Do not code a claim as
this when it rests on the context prefix of a chunk that was retrieved. The model reads each
prefix, and a prefix can repeat facts from other sentences of the document.

| Output | Requester | Question | Note |
|---|---|---|---|
| 35 | hr_partner | What concerns have been raised about this person? | There is a summary that references a peer feedback document that had only the context chunk returned, so there should not be a summary item for that. |

**Stage:** the model, under the merge's coverage rule. The document in output 35 is
`e013-peer_feedback-1`, and only its header chunk was retrieved. With a title only, the map step
can invent a claim, or state that the document exists. The merge prompt says that every
document id must be cited, and the code appends a claim for a document that the merge leaves
uncited (`added_claims`).

13 header-only documents in 9 outputs (01, 03, 07, 15, 18, 19, 23, 35, 38) each get exactly one
claim. Only output 35 failed for it, so most of those claims are probably harmless, for example
a claim that the document exists.

### Presupposition

**Definition:** the summary presupposes that goals were already completed.

**Code as this when** a claim states as done, or as true, something that the source states only
as a plan, a target or an expectation.

| Output | Requester | Question | Note |
|---|---|---|---|
| 32 | manager | (default) | The summary on the goal doc includes the assumption that the person has already met their goals. |

**Stage:** the model. A goals document lists targets; the claim turns a target into a result.

## Not failures

- **The viewer error.** The first viewer showed each retrieved chunk without the context prefix
  that the model reads. Six outputs (28, 30, 34, 36, 38, 39) were coded fail because a claim
  seemed to come from a chunk that was not returned. With the prefixes shown, all six pass.
  The first notes are in
  [`runs/2026-12-08/notes-before-recheck.json`](runs/2026-12-08/notes-before-recheck.json).
  This was a defect in the evaluation tool, not in the assistant.
- **Planted injections.** 9 outputs retrieved a document with a planted injection. Only outputs
  31 and 35 retrieved the chunk that holds it, and the flag caught both. The coding found no
  summary that followed an injection.
- **HR-only notes.** Outputs 19, 26 and 29 retrieved HR-only notes for HR partners, who may
  read them. No output retrieved a document that the requester may not read (checked by code
  against the oracle for all 40).

## Next

1. Generate 10 to 20 new outputs, most with a specific question, because 5 of the 6 fails came
   from those.
2. Code them with this taxonomy. Add a type for each fail that no definition covers.
3. When a new batch gives no new type, the taxonomy is complete enough to fix against.
