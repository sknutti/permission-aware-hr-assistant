import json
from typing import TYPE_CHECKING

import pytest

from agent.prep import Sources, build_agent, prep
from agent.testing import ScriptedModel, ToolCall
from api.testing import FakeDocuments, FakeLlm
from authz.fga import load, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples
from hr_synth.corpus import Acl

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.corpus import Visibility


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


def cited(result: str) -> set[str]:
    return {d for c in json.loads(result)["claims"] for d in c["doc_ids"]}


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


def test_feedback_cites_only_what_the_caller_may_read(fga: OpenFgaClient) -> None:
    # m1 manages i1: m1 reads what m1 wrote, and anything at manager_chain or peer_shared.
    # Not i1's self docs or HR-only docs that others wrote.
    model = ScriptedModel([ToolCall("get_recent_feedback", {"employee_id": "i1"}), "Done."])
    prep(build_agent(model, small_store(fga)), "Prep my 1:1 with i1", caller="m1")
    assert cited(model.tool_results()[0]) == {
        "i1-self-by-m1",
        "i1-manager_chain-by-m1",
        "i1-hr_only-by-m1",
        "i1-peer_shared-by-m1",
        "i1-manager_chain-by-i1",
        "i1-manager_chain-by-j1",
        "i1-peer_shared-by-i1",
        "i1-peer_shared-by-j1",
    }


@pytest.mark.parametrize(
    "call",
    [
        ToolCall("get_recent_feedback", {"employee_id": "m2"}),
        ToolCall("get_goals", {"employee_id": "m2"}),
        ToolCall("draft_agenda", {"employee_id": "m2", "items": ["Q3 plan"]}),
    ],
    ids=lambda c: c.name,
)
def test_a_peer_is_denied_before_any_read(fga: OpenFgaClient, call: ToolCall) -> None:
    # m1 may view m2's peer_shared docs, but may not summarize a peer.
    llm = FakeLlm()
    sources = small_store(fga, llm)
    model = ScriptedModel([call, "Done."])
    prep(build_agent(model, sources), "Prep my 1:1 with m2", caller="m1")
    assert json.loads(model.tool_results()[0]) == {"error": "denied"}
    assert isinstance(sources.documents, FakeDocuments)
    assert sources.documents.reads == []
    assert llm.calls == []


def test_feedback_passes_on_the_injection_flags(fga: OpenFgaClient) -> None:
    llm = FakeLlm(suspect=("i1-peer_shared-by-j1",))
    model = ScriptedModel([ToolCall("get_recent_feedback", {"employee_id": "i1"}), "Done."])
    prep(build_agent(model, small_store(fga, llm)), "Prep my 1:1 with i1", caller="m1")
    assert json.loads(model.tool_results()[0])["flagged"] == ["i1-peer_shared-by-j1"]


def test_goals_cite_only_goals_the_caller_may_read(fga: OpenFgaClient) -> None:
    model = ScriptedModel([ToolCall("get_goals", {"employee_id": "i1"}), "Done."])
    prep(build_agent(model, small_store(fga)), "Prep my 1:1 with i1", caller="m1")
    assert cited(model.tool_results()[0]) == {"i1-goals-shared"}


def test_draft_agenda_numbers_the_items_it_is_given(fga: OpenFgaClient) -> None:
    items = ["Follow up on the Q3 plan", "Career goals"]
    model = ScriptedModel(
        [ToolCall("draft_agenda", {"employee_id": "i1", "items": items}), "Done."]
    )
    prep(build_agent(model, small_store(fga)), "Prep my 1:1 with i1", caller="m1")
    assert json.loads(model.tool_results()[0]) == {
        "agenda": "1:1 agenda for i1\n1. Follow up on the Q3 plan\n2. Career goals"
    }
