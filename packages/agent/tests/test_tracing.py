import json
from typing import TYPE_CHECKING

import duckdb

from agent.budget import Budget
from agent.prep import build_agent, prep
from agent.testing import ScriptedModel, ToolCall, small_store
from agent.tracing import KEEP, record, run_costs
from hr_synth.bedrock import HAIKU_4_5

if TYPE_CHECKING:
    from pathlib import Path

    from openfga_sdk.sync import OpenFgaClient


def rows(path: Path, sql: str) -> list[tuple[object, ...]]:
    with duckdb.connect(str(path), read_only=True) as db:
        found: list[tuple[object, ...]] = []
        for row in db.execute(sql).fetchall():  # DuckDB types rows as tuple[Any, ...]
            found.append(tuple(row))
    return found


def test_a_run_is_one_trace_with_only_allow_listed_attributes(
    fga: OpenFgaClient, tmp_path: Path
) -> None:
    db = tmp_path / "traces.duckdb"
    model = ScriptedModel([ToolCall("list_my_reports", {}), "Done."])
    with record(db):
        prep(build_agent(model, small_store(fga), Budget()), "Who are my reports?", caller="m1")
    names = {str(n) for (n,) in rows(db, "select name from spans")}
    assert {"invoke_agent Strands Agents", "chat", "execute_tool list_my_reports"} <= names
    assert rows(db, "select count(distinct trace_id) from spans") == [(1,)]
    keys = {k for (a,) in rows(db, "select attributes from spans") for k in json.loads(str(a))}
    assert keys <= KEEP


def test_summary_calls_are_chat_spans_under_their_tool(fga: OpenFgaClient, tmp_path: Path) -> None:
    db = tmp_path / "traces.duckdb"
    model = ScriptedModel([ToolCall("get_recent_feedback", {"employee_id": "i1"}), "Done."])
    with record(db):
        prep(build_agent(model, small_store(fga), Budget()), "Prep", caller="m1")
    calls = rows(
        db,
        """
        select c.attributes->>'gen_ai.request.model', c.attributes->>'gen_ai.usage.input_tokens'
        from spans c join spans t on c.parent_id = t.span_id
        where c.name = 'chat' and t.name = 'execute_tool get_recent_feedback'
        """,
    )
    assert calls == [(HAIKU_4_5, "1")] * 9  # 8 map calls + 1 reduce; FakeLlm reports 1 token


def test_a_denied_tool_call_is_an_error_span(fga: OpenFgaClient, tmp_path: Path) -> None:
    db = tmp_path / "traces.duckdb"
    model = ScriptedModel([ToolCall("get_goals", {"employee_id": "m2"}), "Done."])
    with record(db):
        prep(build_agent(model, small_store(fga), Budget()), "Prep", caller="m1")
    tool = rows(
        db, "select status, status_message from spans where name = 'execute_tool get_goals'"
    )
    assert tool == [("ERROR", '{"error": "denied"}')]


def test_a_budget_refusal_is_an_error_span(fga: OpenFgaClient, tmp_path: Path) -> None:
    db = tmp_path / "traces.duckdb"
    call = ToolCall("draft_agenda", {"employee_id": "i1", "items": ["Q3 plan"]})
    model = ScriptedModel([call, "Done."])
    budget = Budget(allowed=frozenset({"get_goals"}))
    with record(db):
        prep(build_agent(model, small_store(fga), budget), "Prep", caller="m1")
    # Strands makes no tool span for a call the hook cancels: the hook writes this one.
    errors = rows(db, "select name, status, status_message from spans where status = 'ERROR'")
    assert errors == [
        ("budget_refusal draft_agenda", "ERROR", "budget: tool not allowed: draft_agenda")
    ]


def test_the_cost_of_a_run_from_its_trace_matches_the_budget(
    fga: OpenFgaClient, tmp_path: Path
) -> None:
    # Agent: 2 turns x 100 input tokens. Summary: 9 calls x (1 in + 1 out).
    db = tmp_path / "traces.duckdb"
    model = ScriptedModel(
        [ToolCall("get_recent_feedback", {"employee_id": "i1"}), "Done."], input_tokens=100
    )
    budget = Budget()
    agent = build_agent(model, small_store(fga), budget)
    with record(db):
        prep(agent, "Prep", caller="m1")
    (run,) = run_costs(db)
    assert (run.input_tokens, run.output_tokens) == (209, 9)
    assert run.usd == budget.spent_usd(agent)
