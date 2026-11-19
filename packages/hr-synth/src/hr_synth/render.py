"""Render documents with Bedrock: bounded fan-out, per-attempt timeouts, throttle-only retries."""

import asyncio
import contextlib
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Unpack, cast

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # stubs are a dev dependency; 3.14 defers annotations, so this is enough
    from mypy_boto3_bedrock_runtime import BedrockRuntimeClient
    from mypy_boto3_bedrock_runtime.type_defs import (
        ConverseRequestTypeDef,
        ConverseResponseTypeDef,
    )

N = 16  # executor threads == pool connections == semaphore permits
CONNECT_TIMEOUT_S = 5.0
ATTEMPT_TIMEOUT_S = 30.0
MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 1.0
BACKOFF_CAP_S = 20.0
RUN_DEADLINE_S = 15 * 60.0
MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


@dataclass(frozen=True, slots=True)
class Doc:
    id: str
    prompt: str


@dataclass(frozen=True, slots=True)
class Rendered:
    doc_id: str
    text: str
    attempts: int


@dataclass(frozen=True, slots=True)
class Failed:
    doc_id: str
    reason: str
    attempts: int


type Outcome = Rendered | Failed


class ConverseClient(Protocol):
    """The one Bedrock call we make. BedrockRuntimeClient and test fakes both satisfy it."""

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef: ...


class AttemptTimeoutError(Exception):
    """One attempt overran ATTEMPT_TIMEOUT_S. Distinct from the run deadline's TimeoutError."""


def make_client() -> BedrockRuntimeClient:
    config = Config(
        max_pool_connections=N,
        connect_timeout=CONNECT_TIMEOUT_S,
        read_timeout=ATTEMPT_TIMEOUT_S,  # bounds the thread we can't cancel
        # total_max_attempts counts the first try; max_attempts counts retries (1 = one retry).
        retries={"total_max_attempts": 1, "mode": "standard"},
    )
    # boto3-stubs-lite returns Any here; cast is the one place the client type is asserted.
    return cast("BedrockRuntimeClient", boto3.client("bedrock-runtime", config=config))


def call_bedrock(client: ConverseClient, doc: Doc) -> str:
    response = client.converse(
        modelId=MODEL_ID,
        messages=[{"role": "user", "content": [{"text": doc.prompt}]}],
        inferenceConfig={"maxTokens": 2048},
    )
    message = response["output"].get("message")
    if message is None:
        raise ValueError(f"no message in response, stopReason={response['stopReason']}")
    return "".join(block.get("text", "") for block in message["content"])


def is_throttle(exc: BaseException) -> bool:
    return (
        isinstance(exc, ClientError)
        and exc.response.get("Error", {}).get("Code") == "ThrottlingException"
    )


def _backoff_s(attempt: int) -> float:
    """Full jitter: uniform over [0, min(cap, base * 2^(attempt-1))]."""
    return random.uniform(0, min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** (attempt - 1)))


async def _attempt(
    doc: Doc,
    client: ConverseClient,
    sem: asyncio.Semaphore,
    executor: ThreadPoolExecutor,
) -> str:
    loop = asyncio.get_running_loop()
    async with sem:  # time spent waiting here is not on the attempt clock
        fut = loop.run_in_executor(executor, call_bedrock, client, doc)
        timeout = asyncio.timeout(ATTEMPT_TIMEOUT_S)
        try:
            async with timeout:
                # shield: a timeout must not detach us from the thread, which keeps running.
                return await asyncio.shield(fut)
        except TimeoutError:
            if not timeout.expired():  # a TimeoutError raised by call_bedrock itself
                raise
            # Hold the permit until the thread exits (read_timeout bounds it), so the
            # executor never queues the next attempt behind a zombie thread.
            with contextlib.suppress(Exception):
                await fut
            raise AttemptTimeoutError(f"attempt exceeded {ATTEMPT_TIMEOUT_S:.0f} s") from None


async def _render_one(
    doc: Doc,
    client: ConverseClient,
    sem: asyncio.Semaphore,
    executor: ThreadPoolExecutor,
    deadline: float,
) -> Outcome:
    attempt = 0
    run_deadline = asyncio.timeout_at(deadline)
    try:
        async with run_deadline:
            while True:
                attempt += 1
                try:
                    text = await _attempt(doc, client, sem, executor)
                    return Rendered(doc.id, text, attempt)
                except Exception as exc:
                    if not is_throttle(exc):
                        raise  # caught below as Failed: no retry
                    if attempt == MAX_ATTEMPTS:
                        return Failed(doc.id, "throttled on every attempt", attempt)
                    await asyncio.sleep(_backoff_s(attempt))  # sleeps without a permit
    except TimeoutError as exc:
        reason = "run deadline reached" if run_deadline.expired() else repr(exc)
        return Failed(doc.id, reason, attempt)
    except Exception as exc:  # per-task catch: one bad doc never cancels its siblings
        return Failed(doc.id, repr(exc), attempt)


async def render_all(docs: list[Doc], client: ConverseClient | None = None) -> list[Outcome]:
    client = client or make_client()
    sem = asyncio.Semaphore(N)
    deadline = asyncio.get_running_loop().time() + RUN_DEADLINE_S
    executor = ThreadPoolExecutor(max_workers=N, thread_name_prefix="bedrock")
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [
                tg.create_task(_render_one(doc, client, sem, executor, deadline)) for doc in docs
            ]
    finally:
        # Don't block the loop on threads still finishing a timed-out call.
        executor.shutdown(wait=False, cancel_futures=True)
    return [task.result() for task in tasks]  # same order as docs


def render(docs: list[Doc]) -> list[Outcome]:
    return asyncio.run(render_all(docs))
