from typing import TYPE_CHECKING

from agent.budget import Budget
from agent.cli import steps
from agent.prep import build_agent, prep
from agent.testing import ScriptedModel, ToolCall, small_store

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient


def test_steps_name_each_tool_call_and_its_outcome_without_text(fga: OpenFgaClient) -> None:
    model = ScriptedModel(
        [
            ToolCall("list_my_reports", {}),
            ToolCall("get_recent_feedback", {"employee_id": "i1"}),
            ToolCall("get_goals", {"employee_id": "m2"}),
            "Done.",
        ]
    )
    agent = build_agent(model, small_store(fga))
    prep(agent, "Prep my 1:1s", caller="m1")
    assert steps(agent.messages) == [
        "list_my_reports() -> reports: i1, i2",
        "get_recent_feedback(i1) -> 8 claims, cited 8, flagged 0",
        "get_goals(m2) -> error: denied",
    ]


def test_steps_show_a_budget_refusal(fga: OpenFgaClient) -> None:
    call = ToolCall("draft_agenda", {"employee_id": "i1", "items": ["Q3 plan"]})
    model = ScriptedModel([call, "Done."])
    agent = build_agent(model, small_store(fga), Budget(allowed=frozenset({"get_goals"})))
    prep(agent, "Prep my 1:1 with i1", caller="m1")
    assert steps(agent.messages) == ["draft_agenda(i1) -> budget: tool not allowed: draft_agenda"]
