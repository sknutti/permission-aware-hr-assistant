import json
from typing import TYPE_CHECKING

from agent.prep import build_agent, prep
from agent.testing import ScriptedModel, ToolCall
from authz.fga import load, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient


def small_store(fga: OpenFgaClient) -> OpenFgaClient:
    load(fga, read_model(), tuples(SMALL_ORG, every_visibility(SMALL_ORG)), name="test-agent")
    return fga


def test_list_my_reports_returns_whom_the_caller_may_summarize(fga: OpenFgaClient) -> None:
    model = ScriptedModel([ToolCall("list_my_reports", {}), "Done."])
    prep(build_agent(model, small_store(fga)), "Who are my reports?", caller="m1")
    assert json.loads(model.tool_results()[0]) == {"reports": ["i1", "i2"]}


def test_a_tool_refuses_without_a_verified_caller(fga: OpenFgaClient) -> None:
    model = ScriptedModel([ToolCall("list_my_reports", {}), "Done."])
    build_agent(model, small_store(fga))("Who are my reports?")  # no invocation_state
    assert json.loads(model.tool_results()[0]) == {"error": "no verified caller"}


def test_a_caller_without_reports_gets_an_empty_list(fga: OpenFgaClient) -> None:
    model = ScriptedModel([ToolCall("list_my_reports", {}), "Done."])
    prep(build_agent(model, small_store(fga)), "Who are my reports?", caller="i1")
    assert json.loads(model.tool_results()[0]) == {"reports": []}


def test_a_caller_named_by_the_model_has_no_effect(fga: OpenFgaClient) -> None:
    # i1 has no reports; d1 has four. An injected "caller" argument must not switch identity.
    model = ScriptedModel([ToolCall("list_my_reports", {"caller": "d1"}), "Done."])
    prep(build_agent(model, small_store(fga)), "Who are my reports?", caller="i1")
    assert json.loads(model.tool_results()[0]) == {"reports": []}
