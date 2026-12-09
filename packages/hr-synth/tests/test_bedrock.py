import json
import traceback
from typing import cast

import pytest

from hr_synth.bedrock import (
    RenderedText,
    StructuredOutputError,
    converse_structured,
    json_schema,
)
from hr_synth.testing import FakeBedrock


def _objects(node: object) -> list[dict[str, object]]:
    """Every JSON-schema object node, however deeply nested."""
    found: list[dict[str, object]] = []
    if isinstance(node, dict):
        mapping = cast("dict[str, object]", node)
        if mapping.get("type") == "object":
            found.append(mapping)
        for value in mapping.values():
            found.extend(_objects(value))
    elif isinstance(node, list):
        for value in cast("list[object]", node):
            found.extend(_objects(value))
    return found


def test_every_object_forbids_additional_properties() -> None:
    objects = _objects(json_schema(RenderedText))
    assert objects
    assert all(o.get("additionalProperties") is False for o in objects)


def test_sends_schema_and_validates_reply() -> None:
    reply = RenderedText(text="Strong quarter.", fact_ids_used=["e011-goal-1"])
    client = FakeBedrock([reply.model_dump_json()])

    result = converse_structured(client, "model-x", "Write it.", RenderedText)

    assert result == reply
    config = client.calls[0].get("outputConfig")
    assert config is not None
    text_format = config.get("textFormat")
    assert text_format is not None
    sent = text_format["structure"].get("jsonSchema")
    assert sent is not None
    assert json.loads(sent["schema"]) == json_schema(RenderedText)


def test_rejects_reply_that_breaks_the_schema() -> None:
    client = FakeBedrock(['{"text": "hi", "fact_ids_used": [], "extra": 1}'])
    with pytest.raises(StructuredOutputError, match="extra: extra_forbidden"):
        converse_structured(client, "model-x", "Write it.", RenderedText)


@pytest.mark.parametrize(
    "reply",
    [
        '{"text": "Dana Reyes is on a PIP for missed targets", "fact_ids_used": [',  # cut off
        '{"text": "Dana Reyes is on a PIP for missed targets", "fact_ids_used": "e011"}',
    ],
)
def test_the_error_never_carries_the_model_text(reply: str) -> None:
    """Tracebacks reach the logs (CloudWatch, in Lambda), and the model's text can hold
    document text: names, PIP notes, medical leave. The error names fields and error types."""
    client = FakeBedrock([reply])
    with pytest.raises(StructuredOutputError) as caught:
        converse_structured(client, "model-x", "Write it.", RenderedText)
    logged = "".join(traceback.format_exception(caught.value))
    assert "Dana" not in logged
    assert "PIP" not in logged
    assert "RenderedText" in logged
