"""The budget hook: an allow-list, a step budget and a cost budget, checked before every tool
call, failing closed. One Budget per run: its counts start at zero.

The cost counts the agent's own model calls (Strands' usage) and the summary pipeline's, which
Strands never sees: build_agent wraps the pipeline's client in Metered, feeding this Meter."""

import threading
from typing import TYPE_CHECKING, Unpack, override

from opentelemetry import trace
from opentelemetry.trace import StatusCode
from strands.hooks import BeforeToolCallEvent, HookProvider

if TYPE_CHECKING:
    from mypy_boto3_bedrock_runtime.type_defs import (
        ConverseRequestTypeDef,
        ConverseResponseTypeDef,
    )
    from strands import Agent
    from strands.hooks import HookRegistry

    from hr_synth.bedrock import ConverseClient

TRACER = trace.get_tracer(__name__)
TOOLS = frozenset({"list_my_reports", "get_recent_feedback", "get_goals", "draft_agenda"})
MAX_TOOL_CALLS = 8
MAX_USD = 0.10
# Haiku 4.5 through the us. geographic profile, on demand, per token: the AWS Price List API,
# us-east-1, read 2026-12-10 ($1.10 and $5.50 per 1M tokens).
USD_PER_INPUT_TOKEN = 1.10 / 1_000_000
USD_PER_OUTPUT_TOKEN = 5.50 / 1_000_000


def usd(input_tokens: int, output_tokens: int) -> float:
    """The cost of Haiku 4.5 tokens: the one price table, for the budget and the traces."""
    return input_tokens * USD_PER_INPUT_TOKEN + output_tokens * USD_PER_OUTPUT_TOKEN


class Meter:
    """Tokens spent outside the agent's own model calls. Thread-safe: map calls run in
    parallel."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self._lock = threading.Lock()

    def add(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens


class Metered:
    """A Converse client that records every response's usage in a Meter."""

    def __init__(self, client: ConverseClient, meter: Meter) -> None:
        self.client = client
        self.meter = meter

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef:
        """One summary-pipeline call, as a `chat` span under the tool call that made it."""
        with TRACER.start_as_current_span("chat") as span:
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.system", "aws.bedrock")
            span.set_attribute("gen_ai.request.model", kwargs["modelId"])
            response = self.client.converse(**kwargs)
            usage = response["usage"]
            span.set_attribute("gen_ai.usage.input_tokens", usage["inputTokens"])
            span.set_attribute("gen_ai.usage.output_tokens", usage["outputTokens"])
        self.meter.add(usage["inputTokens"], usage["outputTokens"])
        return response


class Budget(HookProvider):
    def __init__(
        self,
        allowed: frozenset[str] = TOOLS,
        max_tool_calls: int = MAX_TOOL_CALLS,
        max_usd: float = MAX_USD,
    ) -> None:
        self.allowed = allowed
        self.max_tool_calls = max_tool_calls
        self.max_usd = max_usd
        self.tool_calls = 0
        self.meter = Meter()

    @override
    def register_hooks(self, registry: HookRegistry, **kwargs: object) -> None:
        registry.add_callback(BeforeToolCallEvent, self.before_tool_call)

    def spent_usd(self, agent: Agent) -> float:
        """The run's cost so far: the agent's model calls and the summary pipeline's."""
        usage = agent.event_loop_metrics.accumulated_usage
        tokens_in = usage["inputTokens"] + self.meter.input_tokens
        tokens_out = usage["outputTokens"] + self.meter.output_tokens
        return usd(tokens_in, tokens_out)

    def before_tool_call(self, event: BeforeToolCallEvent) -> None:
        """Fails closed: if the check itself fails, the call is cancelled and the run ends."""
        try:
            self.check(event)
        except Exception as e:  # any failure, by design: an unchecked call must not run
            self.stop(event, f"budget: check failed: {type(e).__name__}")

    def check(self, event: BeforeToolCallEvent) -> None:
        # Every call the model asks for counts, a refused one too: else a model that keeps
        # asking for a blocked tool loops for ever.
        if self.tool_calls >= self.max_tool_calls:
            self.stop(event, f"budget: step budget spent: {self.max_tool_calls} tool calls")
            return
        if self.spent_usd(event.agent) >= self.max_usd:
            self.stop(event, "budget: cost budget spent")
            return
        self.tool_calls += 1
        name = event.tool_use["name"]
        if name not in self.allowed:
            refuse(event, f"budget: tool not allowed: {name}")

    @staticmethod
    def stop(event: BeforeToolCallEvent, reason: str) -> None:
        """Cancel this call, and end the run before the next model turn."""
        refuse(event, reason)
        event.agent.cancel(after_current_tools=True)


def refuse(event: BeforeToolCallEvent, reason: str) -> None:
    """Cancel the call, and record it: Strands makes no span for a cancelled call, so this
    error span is what shows the refusal in the traces."""
    event.cancel_tool = reason
    name = event.tool_use["name"]
    with TRACER.start_as_current_span(f"budget_refusal {name}") as span:
        span.set_attribute("gen_ai.tool.name", name)
        span.set_attribute("gen_ai.tool.call.id", event.tool_use["toolUseId"])
        span.set_status(StatusCode.ERROR, reason)
