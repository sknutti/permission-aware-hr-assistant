# Follow-up questions: short answers

Five questions likely after the design walkthrough. Each answer is meant to be said in under a
minute; the "if pushed" line is the next level down. Details are in [design.md](design.md) and
[ADR-002](adr-002-bedrock-kb-vs-pgvector.md).

## 1. Why filter before retrieval *and* check after?

They solve different problems. The filter is for relevance: an individual contributor can see
12 to 17 of our 296 documents, about 5%, so without it the top 10 results would be mostly other
people's documents, and dropping them would leave almost nothing to summarize. The check is for
correctness: the filter is a list of ids fixed when it was built, so it can't catch a KB that
misapplies it or access revoked a moment later. We proved the check stands alone: with a fake
KB that ignores the filter and returns everything, 16,146 restricted user x document pairs
produce 0 leaks.

*If pushed:* the check runs at OpenFGA's higher consistency, on every returned document, not
just the top n, so a denied chunk never takes an allowed one's slot.

## 2. What happens when someone changes managers?

One OpenFGA write: delete the old `manager` tuple and add the new one, in a single atomic call.
Nothing else changes. The reporting chain is computed, not stored, so everyone above the new
manager gains access and everyone above the old one loses it on the very next query. The vector
index isn't touched, because we filter on document ids from OpenFGA, not on ACL fields copied
into the index. A request already in flight is caught by the after-check; we test that by
revoking a manager tuple mid-query.

*If pushed:* the change comes from the HR system. A reconcile job compares the desired tuples
with the store, applies the difference and reports drift. The old manager keeps documents they
authored, by design: the author always sees their own.

## 3. How does indirect injection reach the model here?

Through the documents themselves. Anyone can write peer feedback, so an attacker can put
instructions into a peer-shared document about a colleague. Retrieval then delivers it to
everyone allowed to read it: the subject, their management chain, the HR partner and the peer
group. Permissions don't stop this, because the reader really is allowed to see that document.
What permissions do is bound the damage: the injection runs with the victim's access, so it can
reach at most what the victim can read. That's 12 to 17 documents for an individual contributor
and 148 for an HR partner, which makes HR partners the valuable target.

*If pushed:* we cut the exfiltration leg of the lethal trifecta in code. The answer renders as
plain text, with no Markdown images, and every link is built from a retrieved `doc_id`, so
there's nowhere for stolen data to go. Each document is also summarized in its own call, so
one payload can't steer another document's summary. Guardrails' prompt-attack filter is an
extra layer, not the control.

## 4. Why not let Managed Knowledge Base ACLs handle it?

AWS's own documentation says it "provides ACL-aware filtering, not a security boundary", and
that it "does not authenticate end users". It matches users by email against ACLs crawled from
the data source at ingestion; for S3, those ACLs come from metadata we would write. Our rule is
a relationship ("anyone above the subject in the reporting chain"), so we would be flattening
the org chart into per-document user lists, refreshed only on sync. That is exactly the
stale-copy problem the design removes. At most it could replace the pre-filter; the after-check
against OpenFGA would still be the authorization.

*If pushed:* it would also change retrieval, not just access. A Managed KB always uses hybrid
search (semantic-only isn't available) and turns on a managed reranker by default. Week 2
measured vector search with no rerank as best on our corpus: hybrid added nothing, and reranking
cut contextual chunks from MRR 0.985 to 0.946.
([AWS: Managed KB ACLs](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-acl.html),
[Retrieve](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-retrieve.html))

## 5. What do you log?

Decisions and ids, never HR text. Per request: a request id, the caller from the verified token,
the target employee, how many documents were visible, the Retrieve call count, the returned and
denied document ids, the cited document ids, and model id, tokens and latency. Never logged:
document text, the prompt sent to the model, or its completion; Bedrock invocation logging stays
off, or goes to CloudWatch with a data-protection policy, because a log full of prompts is a
second copy of the corpus with a weaker ACL. The user's own question is a judgment call, since
it can be sensitive ("concerns about Priya's delivery") but is needed to debug retrieval: the
app log keeps only its length and a hash, and the raw text goes to the trace store, with access
control and short retention.

*If pushed:* any denial in the after-check is a security signal, not noise. With a working
pre-filter it should be zero, so a nonzero count means either the KB misapplied a filter or
access changed mid-request, and either is worth an alert. For access changes, OpenFGA's
`ReadChanges` log says which tuple changed and when, and our writes log who made the change
and why.
