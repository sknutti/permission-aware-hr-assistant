from typing import TYPE_CHECKING, override

from agent.budget import Budget
from agent.prep import build_agent, prep
from agent.testing import ScriptedModel, ToolCall, small_store

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient
    from strands import Agent
    from strands.types.content import Messages


def test_a_tool_off_the_allow_list_is_cancelled(fga: OpenFgaClient) -> None:
    budget = Budget(allowed=frozenset({"list_my_reports"}))
    call = ToolCall("draft_agenda", {"employee_id": "i1", "items": ["Q3 plan"]})
    model = ScriptedModel([call, "Done."])
    prep(build_agent(model, small_store(fga), budget), "Prep my 1:1 with i1", caller="m1")
    assert model.tool_results() == ["budget: tool not allowed: draft_agenda"]


def last_tool_result(messages: Messages) -> str:
    results = [b["toolResult"] for m in messages for b in m["content"] if "toolResult" in b]
    return "".join(str(c.get("text", "")) for c in results[-1]["content"])


def tool_results(messages: Messages) -> list[str]:
    results = [b["toolResult"] for m in messages for b in m["content"] if "toolResult" in b]
    return ["".join(str(c.get("text", "")) for c in r["content"]) for r in results]


def test_a_burst_of_tool_calls_stops_at_the_step_budget(fga: OpenFgaClient) -> None:
    # One turn asks for 20 calls. Strands checks its limits only between turns, so this
    # hook is what stops the burst: 8 calls run, 12 are cancelled, and no turn follows.
    model = ScriptedModel([[ToolCall("list_my_reports", {})] * 20, "Done."])
    agent = build_agent(model, small_store(fga), Budget(max_tool_calls=8))
    result = prep(agent, "Who are my reports?", caller="m1")
    assert result.stop_reason == "cancelled"
    assert len(model.seen) == 1
    spent = "budget: step budget spent: 8 tool calls"
    assert [r == spent for r in tool_results(agent.messages)] == [False] * 8 + [True] * 12


def test_calls_to_a_blocked_tool_also_spend_the_step_budget(fga: OpenFgaClient) -> None:
    call = ToolCall("draft_agenda", {"employee_id": "i1", "items": ["Q3 plan"]})
    model = ScriptedModel([[call] * 20, "Done."])
    budget = Budget(allowed=frozenset({"list_my_reports"}), max_tool_calls=8)
    result = prep(build_agent(model, small_store(fga), budget), "Prep", caller="m1")
    assert result.stop_reason == "cancelled"
    assert len(model.seen) == 1


def test_the_summary_pipeline_spends_the_cost_budget(fga: OpenFgaClient) -> None:
    # FakeLlm reports 1 in + 1 out token a call: 8 map calls + 1 reduce = $0.0000594.
    model = ScriptedModel(
        [
            ToolCall("get_recent_feedback", {"employee_id": "i1"}),
            ToolCall("get_goals", {"employee_id": "i1"}),
            "Done.",
        ]
    )
    budget = Budget(max_usd=0.00005)
    agent = build_agent(model, small_store(fga), budget)
    result = prep(agent, "Prep my 1:1 with i1", caller="m1")
    assert result.stop_reason == "cancelled"
    assert last_tool_result(agent.messages) == "budget: cost budget spent"
    assert round(budget.spent_usd(agent), 7) == 0.0000594


def test_the_agents_own_tokens_spend_the_cost_budget(fga: OpenFgaClient) -> None:
    # Each turn reports 10,000 input tokens: $0.011. The second turn's call finds $0.022.
    model = ScriptedModel([ToolCall("list_my_reports", {})] * 3 + ["Done."], input_tokens=10_000)
    agent = build_agent(model, small_store(fga), Budget(max_usd=0.02))
    result = prep(agent, "Who are my reports?", caller="m1")
    assert result.stop_reason == "cancelled"
    assert len(model.seen) == 2
    assert last_tool_result(agent.messages) == "budget: cost budget spent"


class BrokenBudget(Budget):
    @override
    def spent_usd(self, agent: Agent) -> float:
        raise RuntimeError("no usage")


def test_an_error_in_the_budget_check_cancels_the_call(fga: OpenFgaClient) -> None:
    model = ScriptedModel([ToolCall("list_my_reports", {}), "Done."])
    agent = build_agent(model, small_store(fga), BrokenBudget())
    result = prep(agent, "Who are my reports?", caller="m1")
    assert result.stop_reason == "cancelled"
    assert last_tool_result(agent.messages) == "budget: check failed: RuntimeError"


def test_the_turn_limit_stops_a_loop_the_hook_lets_through(fga: OpenFgaClient) -> None:
    model = ScriptedModel([*[ToolCall("list_my_reports", {})] * 20, "Done."])
    agent = build_agent(model, small_store(fga), Budget(max_tool_calls=100))
    result = prep(agent, "Who are my reports?", caller="m1")
    assert result.stop_reason == "limit_turns"
    assert len(model.seen) == 6
