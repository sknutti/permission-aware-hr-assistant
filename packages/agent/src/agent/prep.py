"""The "Prep my 1:1" agent. Every tool takes the caller from invocation_state, which the
model never sees, and never from its own arguments (OWASP ASI03)."""

import json
from typing import TYPE_CHECKING

# Strands types tool()'s inputSchema as a bare dict: pyright strict reads that as Unknown.
from strands import Agent, ToolContext, tool  # pyright: ignore[reportUnknownVariableType]

from authz.fga import list_summarizable

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient
    from strands.agent import AgentResult
    from strands.models import Model


NO_CALLER = json.dumps({"error": "no verified caller"})


def verified_caller(tool_context: ToolContext) -> str | None:
    """The caller the API verified, or None: then the tool must refuse (fail closed)."""
    caller = tool_context.invocation_state.get("caller")
    return caller if isinstance(caller, str) and caller else None


def build_agent(model: Model, fga: OpenFgaClient) -> Agent:
    """An agent whose tools check the verified caller's permissions in fga."""

    @tool(context=True)
    def list_my_reports(tool_context: ToolContext) -> str:
        """List the ids of the people whose 1:1 you may prepare."""
        caller = verified_caller(tool_context)
        if caller is None:
            return NO_CALLER
        reports = [e for e in list_summarizable(fga, caller) if e != caller]
        return json.dumps({"reports": reports})

    return Agent(model=model, tools=[list_my_reports], callback_handler=None)


def prep(agent: Agent, question: str, caller: str) -> AgentResult:
    """Run the agent for a caller whom the API has already verified."""
    return agent(question, invocation_state={"caller": caller})
