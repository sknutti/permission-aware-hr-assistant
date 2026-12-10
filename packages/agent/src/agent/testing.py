"""A scripted model for offline tests. Imported by tests; never by production code."""

import json
from typing import TYPE_CHECKING, Any, NamedTuple, override

from strands.models import Model

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterable, Sequence

    from pydantic import BaseModel
    from strands.types.content import Messages
    from strands.types.streaming import StreamEvent
    from strands.types.tools import ToolSpec


class ToolCall(NamedTuple):
    """One step of a script: the model asks for this tool with this input."""

    name: str
    input: dict[str, Any]


type Step = ToolCall | str  # a str is the model's final text


class ScriptedModel(Model):
    """Plays a fixed script, one step per model turn, and records every message it is sent,
    so a test sees exactly what the model saw (tool results included)."""

    def __init__(self, script: Sequence[Step]) -> None:
        self.script = list(script)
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
        if isinstance(step, ToolCall):
            n = len(self.seen)
            yield {
                "contentBlockStart": {
                    "start": {"toolUse": {"toolUseId": f"t{n}", "name": step.name}}
                }
            }
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(step.input)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": step}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}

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
