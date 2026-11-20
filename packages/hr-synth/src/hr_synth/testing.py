"""Test doubles for the Bedrock renderer. Imported by tests; never used in production paths."""

import threading
from typing import TYPE_CHECKING, Unpack

from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mypy_boto3_bedrock_runtime.type_defs import (
        ConverseRequestTypeDef,
        ConverseResponseTypeDef,
    )

type Step = str | ClientError


def client_error(code: str, message: str = "") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "Converse")


def throttle() -> ClientError:
    return client_error(
        "ThrottlingException", "Too many requests, please wait before trying again."
    )


def make_response(text: str) -> ConverseResponseTypeDef:
    # The stubs mark all nine keys required, even ones real responses often omit.
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
        "metrics": {"latencyMs": 1},
        "additionalModelResponseFields": {},
        "trace": {},
        "performanceConfig": {},
        "serviceTier": {"type": "default"},
        "ResponseMetadata": {
            "RequestId": "fake",
            "HTTPStatusCode": 200,
            "HTTPHeaders": {},
            "RetryAttempts": 0,
        },
    }


class FakeBedrock:
    """Satisfies bedrock.ConverseClient structurally. Each call consumes one script step."""

    def __init__(self, script: Sequence[Step]) -> None:
        self._script = list(script)
        self._lock = threading.Lock()  # converse runs on executor threads
        self.calls: list[ConverseRequestTypeDef] = []

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef:
        with self._lock:
            self.calls.append(kwargs)
            if not self._script:
                raise AssertionError(f"script exhausted after {len(self.calls) - 1} calls")
            step = self._script.pop(0)
        if isinstance(step, ClientError):
            raise step
        return make_response(step)
