import os
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from api.app import app, converse_client, fga_client, kb_client, kb_id
from api.testing import FakeLlm
from authz.fga import API_URL, connect, load, reachable, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples
from retrieval.testing import FakeKB

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from openfga_sdk.sync import OpenFgaClient
    from starlette.types import ASGIApp, Receive, Scope, Send

    from hr_synth.corpus import Acl


@pytest.fixture(scope="module")
def acls() -> Mapping[str, Acl]:
    return every_visibility(SMALL_ORG)


@pytest.fixture(scope="module")
def fga(acls: Mapping[str, Acl]) -> Iterator[OpenFgaClient]:
    """SMALL_ORG in a fresh store on the local OpenFGA server. Skipped without a server,
    except in CI (REQUIRE_OPENFGA=1), where a missing server must fail, not pass."""
    if not reachable():
        message = f"OpenFGA not reachable at {API_URL}"
        if os.environ.get("REQUIRE_OPENFGA") == "1":
            pytest.fail(message)
        pytest.skip(message)
    client = connect()
    load(client, read_model(), tuples(SMALL_ORG, acls), name="test-api")
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def kb(acls: Mapping[str, Acl]) -> FakeKB:
    """One chunk per document, with the metadata the real KB stores."""
    rows = [
        {"chunk_id": f"{d}#00", "doc_id": d, "subject_employee_id": a.subject_employee_id}
        for d, a in acls.items()
    ]
    return FakeKB(rows, texts={r["chunk_id"]: f"text of {r['doc_id']}" for r in rows})


@pytest.fixture
def llm() -> FakeLlm:
    return FakeLlm()


def with_event(asgi: ASGIApp, employee_id: str | None) -> ASGIApp:
    """The app as Mangum runs it: the Lambda event in the scope, carrying the claims API
    Gateway's JWT authorizer verified. None means no authorizer claims at all."""
    authorizer: dict[str, Any] = (
        {} if employee_id is None else {"jwt": {"claims": {"custom:employee_id": employee_id}}}
    )
    event = {"requestContext": {"requestId": "req-1", "authorizer": authorizer}}

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        await asgi({**scope, "aws.event": event}, receive, send)

    return wrapped


@pytest.fixture
def client(
    fga: OpenFgaClient, kb: FakeKB, llm: FakeLlm
) -> Iterator[Callable[[str | None], TestClient]]:
    """client(caller) -> a TestClient whose requests arrive as that verified employee."""
    app.dependency_overrides = {
        fga_client: lambda: fga,
        kb_client: lambda: kb,
        kb_id: lambda: "kb",
        converse_client: lambda: llm,
    }
    try:
        yield lambda caller: TestClient(with_event(app, caller))
    finally:
        app.dependency_overrides = {}
