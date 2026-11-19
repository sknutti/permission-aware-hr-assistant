import pytest

from hr_synth import render
from hr_synth.render import Doc, Rendered


@pytest.mark.bedrock_live
@pytest.mark.asyncio
async def test_live_converse_round_trip() -> None:
    (outcome,) = await render.render_all([Doc("live-1", "Reply with the single word: ok")])
    assert isinstance(outcome, Rendered), outcome
