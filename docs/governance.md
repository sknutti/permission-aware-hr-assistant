# Governance

As of 2026-12-11. This area changed three times in 2026; check the dates before you cite them.
The sources are law-firm summaries, not legal advice. Intended and out-of-scope uses are in
[model-card.md](model-card.md).

**The main point:** the legal class depends on how people use the assistant, not on the code. The
same code is a likely high-risk system in the EU, and falls under the Colorado and New York City
rules only if its output goes into an employment decision.

## EU AI Act: likely high-risk, from 2 December 2027

- **Annex III point 4(b)** covers AI systems that "monitor and evaluate the performance and
  behaviour of persons" in work relationships. A summary of the feedback about one employee, for
  that employee's manager, does exactly that.
- **The Art. 6(3) exemption probably does not apply.** It needs a written rationale, and it is
  never available for a system that profiles people. A summary that evaluates one named employee's
  work is profiling. The Commission's draft guidelines (consultation from 2026-05-19, not final)
  also say that performance-evaluation tools are likely high-risk.
- **When:** the Digital Omnibus, Regulation (EU) 2026/1744 (in force 2026-07-27), moved the Annex
  III obligations from 2 August 2026 to **2 December 2027**.
- **What it would take:** a risk-management system, data governance, technical documentation,
  logging, instructions for deployers, human oversight, and accuracy, robustness and security,
  then a conformity assessment and registration. An employer that deploys it must also inform its
  workers and their representatives before use.

## Colorado SB 26-189: only if used in an employment decision

- **Status:** signed 2026-05-14, effective **2027-01-01**. It repealed and replaced the Colorado AI
  Act (SB 24-205). The duty to avoid algorithmic discrimination was dropped.
- **Duties:** notice before use, disclosure after an adverse decision, correction of the data, and
  human review.
- **For this assistant:** as an advisory draft, outside employment decisions, it should not trigger
  these duties. If a Colorado employer used it in a decision about pay, promotion or termination,
  it would need all four. The summary's citations would support the disclosure and the
  correction duties; nothing else is built. Check the statute's exact trigger before relying on
  this.

## NYC Local Law 144: only if used for hiring or promotion in NYC

- **Scope:** an automated employment decision tool that substantially helps a hiring or promotion
  decision for a candidate or employee in New York City. Such a tool gives a simplified output: a
  score, a classification, a ranking or a recommendation.
- **For this assistant:** a free-text summary, outside promotion decisions, is probably out of
  scope. If an employer used it to rank people or to recommend someone for promotion, it would
  need a bias audit (impact ratios) within the year before use, a public summary of that audit,
  and notice to employees before use.
- **Enforcement:** a December 2025 New York State Comptroller audit called DCWP enforcement
  "ineffective", and DCWP agreed to tighten complaint handling.

## NIST AI RMF and the GenAI profile (AI 600-1): controls built

Voluntary frameworks. This table maps the controls that exist to the RMF functions and to three
AI 600-1 risks.

| RMF function | Controls built |
|---|---|
| Govern | Intended and out-of-scope uses ([model-card.md](model-card.md)); every eval threshold has a written reason, and a lower threshold needs one ([thresholds.toml](../evals/thresholds.toml)); paid eval runs need an approval |
| Map | Threat model with the lethal trifecta and the OWASP LLM 2026 risks ([design.md](design.md)); synthetic data only |
| Measure | Gates in CI; a judge validated against a person's labels; error analysis with a failure taxonomy; red team on the endpoint and the agent ([evals/README.md](../evals/README.md)) |
| Manage | One failure fixed with before and after numbers; agent budgets that fail closed; `authz reconcile` for access drift; `make destroy` for every stack |

| AI 600-1 risk | Controls built |
|---|---|
| Confabulation | Structured `{claim, doc_ids}` output; citations checked in code; unsupported-claim judge; omission rate |
| Data privacy | Access decided by OpenFGA on every request; leak gates at 0; logs hold ids and counts, never HR text; PII scan of logs, eval files and errors |
| Information integrity | Each claim cites its source, and the requester can open it; injection documents are flagged and shown |

## Gaps before any real use

- A human-oversight process outside the code: who reviews a summary before it reaches any decision.
- A way to detect use that is out of scope. Today the out-of-scope list is a policy only.
- An alarm on after-check denials, and the Week 8 hardening (correlation ids, KMS, IAM checked on
  AWS).
- A fairness evaluation across groups. None exists, so no use in a decision about people is
  supported.
