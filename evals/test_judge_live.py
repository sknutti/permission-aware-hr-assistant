"""The judge on real Bedrock, with planted claims built from fact seeds (never from recorded
summaries, so the hand-labelled pairs stay unseen). Costs about $0.01 with Sonnet 4.6.

    AWS_PROFILE=pa-rag uv run pytest -m bedrock_live evals/test_judge_live.py
"""

import json

import pytest
from gates import CORPUS
from judge import Judge

from hr_synth.bedrock import make_client
from hr_synth.models import FactSet

DOC = "e032-review-1"


@pytest.mark.bedrock_live
def test_the_judge_passes_a_stated_fact_and_fails_an_invented_one() -> None:
    facts = {
        f.fact_id: f for f in FactSet.model_validate_json((CORPUS / "facts.json").read_text()).facts
    }
    labels = json.loads((CORPUS / "labels.json").read_text())
    stated = next(x["fact_ids_used"] for x in labels if x["doc_id"] == DOC)
    stated_texts = {facts[f].text for f in stated}
    true_claim = facts[stated[0]].text
    invented = next(
        f.text
        for f in facts.values()
        if f.subject_id != "e032" and f.kind == "goal" and f.text not in stated_texts
    )
    judge = Judge(make_client(), CORPUS)
    assert judge.claim(true_claim, [DOC]).supported
    assert not judge.claim(invented, [DOC]).supported
