import pytest

from hr_synth import render
from hr_synth.render import Doc, Rendered


@pytest.mark.bedrock_live
@pytest.mark.asyncio
async def test_live_converse_round_trip() -> None:
    doc = Doc("live-1", "Write the single word ok. No facts were given, so fact_ids_used is empty.")
    (outcome,) = await render.render_all([doc])
    assert isinstance(outcome, Rendered), outcome
    assert outcome.output.text
