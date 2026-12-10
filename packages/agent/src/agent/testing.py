"""A scripted model for offline tests. Imported by tests; never by production code."""

import json
from typing import TYPE_CHECKING, Any, NamedTuple, override

from strands.models import Model

from agent.prep import Sources
from api.testing import FakeDocuments, FakeLlm
from authz.fga import load, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples
from hr_synth.corpus import Acl

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterable, Sequence

    from openfga_sdk.sync import OpenFgaClient
    from pydantic import BaseModel
    from strands.types.content import Messages
    from strands.types.streaming import StreamEvent
    from strands.types.tools import ToolSpec

    from hr_synth.corpus import Visibility


class ToolCall(NamedTuple):
    """One step of a script: the model asks for this tool with this input."""

    name: str
    input: dict[str, Any]


# A list is several tool calls in one turn (a parallel batch); a str is the final text.
type Step = ToolCall | list[ToolCall] | str


class ScriptedModel(Model):
    """Plays a fixed script, one step per model turn, and records every message it is sent,
    so a test sees exactly what the model saw (tool results included)."""

    def __init__(self, script: Sequence[Step], input_tokens: int = 0) -> None:
        self.script = list(script)
        self.input_tokens = input_tokens  # the usage each turn reports
        self.seen: list[Messages] = []

    @override
    def update_config(self, **model_config: Any) -> None:
        pass

    @override
    def get_config(self) -> dict[str, Any]:
        return {}

    @override
    def structured_output[T: BaseModel](
        self,
        output_model: type[T],
        prompt: Messages,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[dict[str, T | Any]]:
        raise NotImplementedError

    @override
    async def stream(
        self,
        messages: Messages,
        tool_specs: list[ToolSpec] | None = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncIterable[StreamEvent]:
        self.seen.append(list(messages))
        step = self.script.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if not isinstance(step, str):
            n = len(self.seen)
            for i, call in enumerate([step] if isinstance(step, ToolCall) else step):
                use_id = f"t{n}-{i}"
                yield {
                    "contentBlockStart": {
                        "start": {"toolUse": {"toolUseId": use_id, "name": call.name}}
                    }
                }
                yield {
                    "contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(call.input)}}}
                }
                yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": step}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {
            "metadata": {
                "usage": {
                    "inputTokens": self.input_tokens,
                    "outputTokens": 0,
                    "totalTokens": self.input_tokens,
                },
                "metrics": {"latencyMs": 0},
            }
        }

    def tool_results(self) -> list[str]:
        """The text of every tool result the model was sent, in order."""
        last = self.seen[-1] if self.seen else []
        return [
            str(c["text"])
            for m in last
            for block in m["content"]
            if "toolResult" in block
            for c in block["toolResult"]["content"]
            if "text" in c
        ]


def goals(doc_id: str, visibility: Visibility) -> Acl:
    return Acl(
        doc_id=doc_id,
        subject_employee_id="i1",
        author_id="i1",
        doc_type="goals",
        visibility=visibility,
        org_unit="t1",
    )


# One review per (subject, visibility, author), and two of i1's goals: one m1 may read.
ACLS = {
    **every_visibility(SMALL_ORG),
    "i1-goals-shared": goals("i1-goals-shared", "manager_chain"),
    "i1-goals-private": goals("i1-goals-private", "self"),
}


def small_store(fga: OpenFgaClient, llm: FakeLlm | None = None) -> Sources:
    load(fga, read_model(), tuples(SMALL_ORG, ACLS), name="test-agent")
    return Sources(
        fga=fga,
        llm=llm or FakeLlm(),
        documents=FakeDocuments({d: f"text of {d}" for d in ACLS}),
        acls=ACLS,
    )
