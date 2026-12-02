"""POST /summaries/{employee_id} against SMALL_ORG in a real OpenFGA.

d1 directs m1 and m2; m1 manages i1 and i2, m2 manages j1; h1 is everyone's HR partner.
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from authz.testing import SMALL_ORG
from hr_synth.oracle import allowed

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hr_synth.corpus import Acl
    from retrieval.testing import FakeKB

type Client = Callable[[str | None], TestClient]  # client(caller), from conftest


def _visible_about(acls: Mapping[str, Acl], caller: str, subject: str) -> set[str]:
    user = SMALL_ORG.by_id()[caller]
    return {
        d
        for d, a in acls.items()
        if a.subject_employee_id == subject and allowed(SMALL_ORG, user, a)
    }


@pytest.mark.parametrize(
    "caller",
    [
        "m1",  # manager
        "d1",  # skip-level
        "h1",  # HR partner
        "i1",  # self
    ],
)
def test_allowed_callers_get_only_documents_about_i1_they_may_read(
    client: Client, acls: Mapping[str, Acl], caller: str
) -> None:
    r = client(caller).post("/summaries/i1", json={})
    assert r.status_code == 200, r.text
    cited = {c["doc_id"] for c in r.json()["citations"]}
    assert cited == _visible_about(acls, caller, "i1")


@pytest.mark.parametrize(
    "caller",
    [
        "i2",  # peer: may read i1's peer_shared documents, may not ask for a summary
        "j1",  # another team
        "m2",  # another manager
    ],
)
def test_everyone_else_gets_403_before_any_retrieval(client: Client, caller: str) -> None:
    r = client(caller).post("/summaries/i1", json={})
    assert r.status_code == 403


def test_a_403_never_reaches_the_kb(client: Client, kb: FakeKB) -> None:
    assert client("i2").post("/summaries/i1", json={}).status_code == 403
    assert kb.calls == 0


def test_no_verified_caller_is_401(client: Client) -> None:
    assert client(None).post("/summaries/i1", json={}).status_code == 401


@pytest.mark.parametrize("claim", ["", "I1", "i1#viewer", "employee:i1", "i" * 17])
def test_a_malformed_caller_claim_is_401(client: Client, claim: str) -> None:
    assert client(claim).post("/summaries/i1", json={}).status_code == 401


@pytest.mark.parametrize("target", ["I1", "i1%23viewer", "employee:i1"])
def test_a_malformed_employee_id_is_422(client: Client, target: str) -> None:
    assert client("m1").post(f"/summaries/{target}", json={}).status_code == 422


def test_an_unknown_employee_is_403_not_404(client: Client) -> None:
    assert client("m1").post("/summaries/x999", json={}).status_code == 403


def test_the_log_holds_ids_and_a_question_hash_never_the_question(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    question = "Concerns about I1's delivery?"
    with caplog.at_level(logging.INFO, logger="api"):
        r = client("m1").post("/summaries/i1", json={"question": question})
    assert r.status_code == 200
    (line,) = [rec.getMessage() for rec in caplog.records if rec.name == "api"]
    assert question not in line
    assert '"question_chars": 29' in line
    assert '"request_id": "req-1"' in line
    assert '"decision": "allow"' in line
