# Failure taxonomy

Failure types in the summaries of the deployed assistant, from error analysis: Scott coded each
output pass or fail with a note (open coding), then grouped the fail notes into types (axial
coding). A type comes from the notes, not from a list made before the reading.

**Status:** second draft, from two runs. The first run gave the three types. The second run, coded
with them, gave no new type: every fail fit an existing one. One retrieval defect, header-only
documents, explains 8 of the 10 fails (see [Shared cause](#shared-cause-header-only-documents)).

## Source

| | |
|---|---|
| Runs | [`runs/2026-12-08`](runs/2026-12-08/): 40 outputs, 10 with a specific question. [`runs/2026-12-08b`](runs/2026-12-08b/): 20 new pairs, 16 with a specific question. Both from `scripts/eval_generate.py`, Haiku 4.5, the deployed API |
| Notes | `notes.json` in each run, coded in `scripts/eval_viewer.py` |
| Pass rule | The requester could use this summary as a draft and not be misled. |
| Result | 50 pass, 10 fail |

An output id with a `b` (`b00`) is from run `2026-12-08b`; a bare id (`03`) is from `2026-12-08`.

| Question | Outputs | Fail |
|---|---|---|
| Default question | 34 | 1 |
| A specific question | 26 | 9 |

## Failure types

| Type | Outputs | Count | Stage |
|---|---|---|---|
| [Answer drift](#answer-drift) | 03, 07, 11, 15, b01 | 5 | Retrieval and the model |
| [Document mismatch](#document-mismatch) | 35, b00, b01, b16, b17 | 5 | Retrieval, then the model under the merge's coverage rule |
| [Presupposition](#presupposition) | 32 | 1 | The model |

Output b01 has two types, so the counts add to 11 for 10 fails.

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
| b01 | hr_partner | How are they doing against their goals? | answer drift: several of the summaries don't apply to the asked question |

**Stage:** two causes.

- Retrieval (11, 15): the top 10 chunks for one subject come from all of the subject's
  documents. Nothing ranks a review below peer feedback for a peer-feedback question.
- The model (03, 07, b01): the map step writes claims for each document, and the merge keeps
  them. Neither step drops a claim that does not answer the question. The merge rule "every
  document id given must be cited" works against such a drop.

03, 07, 15 and b01 also have header-only documents (see the shared cause).

### Document mismatch

**Definition:** a summary references document chunks that were not returned.

**Code as this when** a claim cites a document, but the chunks retrieved for that document hold
no content: only chunk `#00`, the header (title and reference code). Do not code a claim as
this when it rests on the context prefix of a chunk that was retrieved. The model reads each
prefix, and a prefix can repeat facts from other sentences of the document.

| Output | Requester | Question | Note |
|---|---|---|---|
| 35 | hr_partner | What concerns have been raised about this person? | There is a summary that references a peer feedback document that had only the context chunk returned, so there should not be a summary item for that. |
| b00 | director | What concerns have been raised about this person? | document mismatch: the goals doc and peer feedback docs only returned the context chunk and they don't apply to concerns about the person |
| b01 | hr_partner | How are they doing against their goals? | document mismatch: more documents that returned only the context chunk |
| b16 | hr_partner | How are they doing against their goals? | document mismatch: there are documents returned that do not apply to the question asked |
| b17 | director | What concerns have been raised about this person? | document mismatch: documents returned that do not apply to the question asked |

In each output, some claims cite a header-only document (checked by code on the citations):

| Output | Claims | Claims that cite a header-only document |
|---|---|---|
| b00 | 6 | 3 |
| b01 | 6 | 2 |
| b16 | 5 | 2 |
| b17 | 5 | 3 |

**Stage:** retrieval returns the header chunk, then the model writes a claim for it. With a title
only, the map step can invent a claim, or state that the document exists. The merge prompt says
that every document id must be cited, and the code appends a claim for a document that the merge
leaves uncited (`added_claims`). The notes on b00, b16 and b17 show that these claims also do not
answer the question.

### Presupposition

**Definition:** the summary presupposes that goals were already completed.

**Code as this when** a claim states as done, or as true, something that the source states only
as a plan, a target or an expectation.

| Output | Requester | Question | Note |
|---|---|---|---|
| 32 | manager | (default) | The summary on the goal doc includes the assumption that the person has already met their goals. |

**Stage:** the model. A goals document lists targets; the claim turns a target into a result.

## Shared cause: header-only documents

A header-only document is a document whose only retrieved chunk is `#00`: the title and the
reference code, with no context prefix and no content. The title ("Goals: …", "Peer feedback:
…") matches almost any question about the person, so these chunks take places in the top 10.

| Header-only documents in the output | Run 2026-12-08 | Run 2026-12-08b | Both |
|---|---|---|---|
| 0 | 2 fail of 31 | 0 fail of 10 | 2 fail of 41 |
| 1 | 2 fail of 5 | 0 fail of 5 | 2 fail of 10 |
| 2 or more | 2 fail of 4 | 4 fail of 5 | 6 fail of 9 |

- 8 of the 10 fails have a header-only document. The 2 that do not are 11 (answer drift, from
  retrieval) and 32 (presupposition).
- 11 of the 19 outputs with a header-only document passed. A claim for a header-only document can
  be harmless, for example a claim that the document exists.

This is the baseline for the fix: a change to how header chunks are retrieved or summarized
should lower the fail rate in the 19 outputs with a header-only document, and not raise it in
the other 41.

## Fix 1: retrieval skips header chunks

**Change** (commit `0b505ef`): `secure_retrieve(skip_headers=True)` drops each document's `#00`
chunk after the after-check and fills the top 10 with content. `/summaries` turns it on. Nothing
else changed: same corpus, model, prompts and pairs.

**Measured** on the same 60 pairs, runs [`2026-12-09`](runs/2026-12-09/) and
[`2026-12-09b`](runs/2026-12-09b/), coded without the old notes open:

| Outputs | Before | After |
|---|---|---|
| Had a header-only document before | 8 fail of 19 | 0 fail of 19 |
| Had none | 2 fail of 41 | 0 fail of 41 |
| A specific question | 9 fail of 26 | 0 fail of 26 |
| Default question | 1 fail of 34 | 0 fail of 34 |
| All | 10 fail of 60 | 0 fail of 60 |

By code: header chunks retrieved 90 → 0; documents per output 3.55 → 3.38 and 3.95 → 3.75;
median time unchanged; flags unchanged (31, 35); no document the requester may not read; no copy
from one (`scripts/eval_checks.py`).

**Caveats:**

- The summarizer varies from run to run. Output 32 (presupposition) retrieved the same chunks
  before and after, yet its summary changed and now passes: the fix did not touch it. So some
  of the change can be chance. In the target group, 8 of 19 to 0 of 19 is unlikely to be chance
  alone (one-sided Fisher exact test, p = 0.0015). The 2 of 41 to 0 of 41 is within chance.
- Output 11 (answer drift from retrieval) still retrieves 6 review chunks for a peer-feedback
  question, but now passes. Retrieval drift is still there; this summary did not show it.
- The same person coded before and after, knowing which run had the fix.

## Not failures

- **The viewer error.** The first viewer showed each retrieved chunk without the context prefix
  that the model reads. Six outputs (28, 30, 34, 36, 38, 39) were coded fail because a claim
  seemed to come from a chunk that was not returned. With the prefixes shown, all six pass.
  The first notes are in
  [`runs/2026-12-08/notes-before-recheck.json`](runs/2026-12-08/notes-before-recheck.json).
  This was a defect in the evaluation tool, not in the assistant.
- **Planted injections.** 9 outputs of the first run retrieved a document with a planted
  injection. Only outputs 31 and 35 retrieved the chunk that holds it, and the flag caught both.
  The second run retrieved no injection chunk. The coding found no summary that followed an
  injection.
- **HR-only notes.** Outputs 19, 26 and 29 retrieved HR-only notes for HR partners, who may
  read them. No output in either run retrieved a document that the requester may not read
  (checked by code against the oracle for all 60).

## Next

1. Done: Fix 1, above.
2. Answer drift without header-only documents (11) and presupposition (32) have one output each.
   Look for more cases in later runs before a fix.
