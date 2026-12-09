"""Scan logs, eval artifacts and error messages with the PII guardrail (P5), and measure its
recall against the org's names, emails and employee ids (evals/pii.py).

    GR=$(TF_WORKSPACE=aws terraform -chdir=infra output -raw pii_guardrail_id)
    AWS_PROFILE=pa-rag PYTHONPATH=evals uv run python scripts/pii_scan.py "$GR" 1 \
      evals/pii_scan.json

Surfaces, one ApplyGuardrail call per text:
- corpus: every document (title and body).
- outputs: the claims of each summary in the newest runs, one text per summary.
- judge_reasons: the judges' reasons on the hand-labelled claims.
- logs: the API's summary log record for each of those summaries, built as app.py builds it.
- errors_before / errors_after: the traceback when the model's JSON for each summary is cut off
  half way: pydantic's own error (before) and StructuredOutputError (after).
- sensitive_facts: the seeded PIP, pay and medical-leave facts, to see what the guardrail finds
  in HR content.

Costs about $0.08 ($0.10 per 1,000 text units; the employee-id regex is free).
Writes and prints counts and rates only: never a text or a match.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from pii import Output, Tally, Truth, cut_off, error_after, error_before, outputs, total

from hr_synth.bedrock import make_client
from hr_synth.models import FactSet, Org
from retrieval.chunking import load_corpus

if TYPE_CHECKING:
    from mypy_boto3_bedrock_runtime.type_defs import ApplyGuardrailResponseTypeDef

CORPUS = Path("corpus")
VERDICTS = sorted(Path("evals/labels").glob("verdicts-*.json"))
WORKERS = 4


def log_record(o: Output) -> str:
    """The fields app.py logs for an allowed summary, from a recorded output."""
    return json.dumps(
        {
            "request_id": f"req-{o.id}",
            "caller": o.requester,
            "employee_id": o.subject,
            "decision": "allow",
            "cited_doc_ids": sorted({d for c in o.summary for d in c.doc_ids}),
            "flagged_doc_ids": o.flagged,
        }
    )


def surfaces() -> dict[str, list[str]]:
    outs = outputs()
    facts = FactSet.model_validate_json((CORPUS / "facts.json").read_text()).facts
    reasons = [
        v["reason"]
        for f in VERDICTS
        for k, v in json.loads(f.read_text()).items()
        if k != "model_id"
    ]
    return {
        "corpus": [f"{d.title}\n\n{d.body}" for d in load_corpus(CORPUS)],
        "outputs": ["\n".join(c.claim for c in o.summary) for o in outs],
        "judge_reasons": reasons,
        "logs": [log_record(o) for o in outs],
        "errors_before": [error_before(cut_off(o)) for o in outs],
        "errors_after": [error_after(cut_off(o)) for o in outs],
        "sensitive_facts": [f.text for f in facts if f.sensitive],
    }


def main() -> None:
    guardrail, version, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    truth = Truth.from_org(Org.model_validate_json((CORPUS / "org.json").read_text()))
    client = make_client()

    def scan(text: str) -> ApplyGuardrailResponseTypeDef:
        response = client.apply_guardrail(
            guardrailIdentifier=guardrail,
            guardrailVersion=version,
            source="OUTPUT",
            content=[{"text": {"text": text}}],
        )
        return response

    tallies: dict[str, Tally] = {}
    units = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for name, texts in surfaces().items():
            tally = Tally()
            for text, response in zip(texts, pool.map(scan, texts), strict=True):
                tally.add(truth, text, response)
                units += response["usage"]["sensitiveInformationPolicyUnits"]
            tallies[name] = tally
            print(name, json.dumps(tally.summary()))
    result = {
        "guardrail_version": version,
        "billed_units": units,
        "surfaces": {k: v.summary() for k, v in tallies.items()},
        "all_but_errors_after": total(
            v for k, v in tallies.items() if k != "errors_after"
        ).summary(),
    }
    out.write_text(json.dumps(result, indent=1) + "\n")
    print(f"{out}: billed units {units} (about ${units / 10000:.3f})")


if __name__ == "__main__":
    main()
