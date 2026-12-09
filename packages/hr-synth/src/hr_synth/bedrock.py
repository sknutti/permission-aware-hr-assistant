"""Bedrock Converse with structured output: a pydantic model in, a validated instance out."""

import json
from typing import TYPE_CHECKING, Any, Protocol, Unpack, cast

import boto3
from botocore.config import Config
from pydantic import ValidationError

from hr_synth.models import Frozen

if TYPE_CHECKING:  # stubs are a dev dependency; 3.14 defers annotations, so this is enough
    from mypy_boto3_bedrock_runtime import BedrockRuntimeClient
    from mypy_boto3_bedrock_runtime.type_defs import (
        ConverseRequestTypeDef,
        ConverseResponseTypeDef,
    )
    from pydantic import BaseModel

# Nova Lite rejects outputConfig ("This model doesn't support the outputConfig field").
HAIKU_4_5 = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
MODEL_ID = HAIKU_4_5

POOL_SIZE = 16  # render.N: one pooled connection per executor thread
CONNECT_TIMEOUT_S = 5.0
# A schema's first structured-output call can take ~90 s while Bedrock compiles it.
READ_TIMEOUT_S = 120.0


class StructuredOutputError(ValueError):
    """The model's output failed its schema. The message names the fields and the error types,
    never the output: it can hold document text, and a traceback reaches the logs."""


class ConverseClient(Protocol):
    """The one Bedrock call we make. BedrockRuntimeClient and test fakes both satisfy it."""

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef: ...


class RenderedText(Frozen):
    """What the P1 renderer asks the model for."""

    text: str
    fact_ids_used: list[str]


def make_client() -> BedrockRuntimeClient:
    config = Config(
        max_pool_connections=POOL_SIZE,
        connect_timeout=CONNECT_TIMEOUT_S,
        read_timeout=READ_TIMEOUT_S,  # bounds the thread render.py can't cancel
        # total_max_attempts counts the first try; max_attempts counts retries (1 = one retry).
        retries={"total_max_attempts": 1, "mode": "standard"},
    )
    # boto3-stubs-lite returns Any here; cast is the one place the client type is asserted.
    return cast("BedrockRuntimeClient", boto3.client("bedrock-runtime", config=config))


def json_schema(output: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema. Frozen's extra="forbid" emits additionalProperties:false."""
    return output.model_json_schema()


def converse_structured[T: BaseModel](
    client: ConverseClient,
    model_id: str,
    prompt: str,
    output: type[T],
    *,
    max_tokens: int = 1024,
    system: str | None = None,
) -> T:
    request: ConverseRequestTypeDef = {
        "modelId": model_id,
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": {"maxTokens": max_tokens},
        "outputConfig": {
            "textFormat": {
                "type": "json_schema",
                "structure": {
                    "jsonSchema": {
                        "schema": json.dumps(json_schema(output)),
                        "name": output.__name__,
                    }
                },
            }
        },
    }
    if system is not None:
        request["system"] = [{"text": system}]
    response = client.converse(**request)
    message = response["output"].get("message")
    if message is None:
        raise ValueError(f"no message in response, stopReason={response['stopReason']}")
    text = "".join(block.get("text", "") for block in message["content"])
    try:
        return output.model_validate_json(text)
    except ValidationError as e:
        errors = e.errors(include_input=False, include_url=False, include_context=False)
        where = "; ".join(
            f"{'.'.join(map(str, x['loc'])) or '(root)'}: {x['type']}" for x in errors
        )
        # from None: the chained ValidationError would print the output in the traceback.
        raise StructuredOutputError(
            f"{output.__name__}: {len(errors)} errors, stopReason={response['stopReason']}: {where}"
        ) from None
