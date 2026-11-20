"""Render documents with Bedrock: bounded fan-out, per-attempt timeouts, throttle-only retries."""

import asyncio
import contextlib
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from hr_synth.bedrock import (
    MODEL_ID,
    POOL_SIZE,
    READ_TIMEOUT_S,
    RenderedText,
    converse_structured,
    make_client,
)

if TYPE_CHECKING:
    from hr_synth.bedrock import ConverseClient

N = POOL_SIZE  # executor threads == pool connections == semaphore permits
ATTEMPT_TIMEOUT_S = READ_TIMEOUT_S
MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 1.0
BACKOFF_CAP_S = 20.0
RUN_DEADLINE_S = 15 * 60.0
MAX_TOKENS = 2048


@dataclass(frozen=True, slots=True)
class Doc:
    id: str
    prompt: str


@dataclass(frozen=True, slots=True)
class Rendered:
    doc_id: str
    output: RenderedText
    attempts: int


@dataclass(frozen=True, slots=True)
class Failed:
    doc_id: str
    reason: str
    attempts: int


type Outcome = Rendered | Failed


class AttemptTimeoutError(Exception):
    """One attempt overran ATTEMPT_TIMEOUT_S. Distinct from the run deadline's TimeoutError."""


def call_bedrock(client: ConverseClient, doc: Doc) -> RenderedText:
    return converse_structured(client, MODEL_ID, doc.prompt, RenderedText, max_tokens=MAX_TOKENS)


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
) -> RenderedText:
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
                    output = await _attempt(doc, client, sem, executor)
                    return Rendered(doc.id, output, attempt)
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


def render(docs: list[Doc], client: ConverseClient | None = None) -> list[Outcome]:
    return asyncio.run(render_all(docs, client))
