import os
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from api.app import app, converse_client, documents, fga_client, kb_client, kb_id, org
from api.testing import FakeDocuments, FakeLlm, with_event
from authz.fga import API_URL, connect, load, reachable, read_model
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import tuples
from retrieval.testing import FakeKB

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from openfga_sdk.sync import OpenFgaClient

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
    """A header chunk (#00) and one content chunk (#01) per document, with the metadata the
    real KB stores. Every header ranks above every content chunk: the worst case for headers."""
    rows = [
        {"chunk_id": f"{d}#{n}", "doc_id": d, "subject_employee_id": a.subject_employee_id}
        for n in ("00", "01")
        for d, a in acls.items()
    ]
    return FakeKB(rows, texts={r["chunk_id"]: f"text of {r['doc_id']}" for r in rows})


@pytest.fixture
def docs(acls: Mapping[str, Acl]) -> FakeDocuments:
    """One source document per ACL'd document id."""
    return FakeDocuments({d: f"source of {d}" for d in acls})


@pytest.fixture
def llm() -> FakeLlm:
    return FakeLlm()


@pytest.fixture
def client(
    fga: OpenFgaClient, kb: FakeKB, llm: FakeLlm, docs: FakeDocuments
) -> Iterator[Callable[[str | None], TestClient]]:
    """client(caller) -> a TestClient whose requests arrive as that verified employee."""
    app.dependency_overrides = {
        fga_client: lambda: fga,
        kb_client: lambda: kb,
        kb_id: lambda: "kb",
        converse_client: lambda: llm,
        documents: lambda: docs,
        org: lambda: SMALL_ORG,
    }
    try:
        yield lambda caller: TestClient(with_event(app, caller))
    finally:
        app.dependency_overrides = {}
