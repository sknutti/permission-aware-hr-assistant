import pytest

from hr_synth import render
from hr_synth.bedrock import MODEL_ID, RenderedText
from hr_synth.render import Doc, Failed, Rendered
from hr_synth.testing import FakeBedrock, client_error, throttle

DOC = Doc("doc-1", "Write a one-line HR policy summary.")
OK = RenderedText(text="ok", fact_ids_used=[]).model_dump_json()


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_backoff")
@pytest.mark.parametrize(
    ("fake_client", "expected_type", "expected_attempts"),
    [
        pytest.param([OK], Rendered, 1, id="first-try-succeeds"),
        pytest.param([throttle(), throttle(), OK], Rendered, 3, id="two-throttles-then-ok"),
        pytest.param(
            [client_error("ValidationException", "bad model id")],
            Failed,
            1,
            id="validation-no-retry",
        ),
        pytest.param(["not json"], Failed, 1, id="unparseable-reply-no-retry"),
        pytest.param([throttle()] * render.MAX_ATTEMPTS, Failed, 5, id="throttled-out"),
    ],
    indirect=["fake_client"],
)
async def test_render_one_doc(
    fake_client: FakeBedrock,
    expected_type: type[Rendered | Failed],
    expected_attempts: int,
) -> None:
    (outcome,) = await render.render_all([DOC], fake_client)

    assert type(outcome) is expected_type
    assert outcome.attempts == expected_attempts
    assert len(fake_client.calls) == expected_attempts  # one call per attempt: nothing hidden
    assert fake_client.calls[0]["modelId"] == MODEL_ID
    assert "outputConfig" in fake_client.calls[0]
    if isinstance(outcome, Rendered):
        assert outcome.output.text == "ok"
