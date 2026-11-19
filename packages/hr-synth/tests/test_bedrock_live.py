import pytest

from hr_synth.bedrock import HAIKU_4_5, RenderedText, converse_structured
from hr_synth.render import make_client

PROMPT = """Write two sentences of manager notes about a synthetic employee, using only these facts.
Return the ids of the facts you used.

- e011-goal-1: Ship the event pipeline migration by the end of Q2
- e011-strength-1: Calm and methodical during incidents
"""


@pytest.mark.bedrock_live
def test_structured_output_round_trip() -> None:
    result = converse_structured(make_client(), HAIKU_4_5, PROMPT, RenderedText)
    assert result.text
    assert set(result.fact_ids_used) <= {"e011-goal-1", "e011-strength-1"}
