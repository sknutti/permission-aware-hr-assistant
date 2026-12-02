"""The app finds its OpenFGA store by name, as `authz reconcile` leaves it."""

import uuid
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from openfga_sdk.models import CreateStoreRequest

from api.app import app, converse_client, fga_client, kb_client, kb_id
from api.testing import FakeLlm, with_event
from authz.fga import can_summarize, connect, load, read_model
from authz.reconcile import reconcile
from authz.testing import SMALL_ORG
from authz.tuples import tuples

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.corpus import Acl
    from retrieval.testing import FakeKB


@pytest.fixture
def store_name(fga: OpenFgaClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A fresh store name in OPENFGA_STORE_NAME; its stores are deleted afterwards."""
    name = f"test-api-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("OPENFGA_STORE_NAME", name)
    fga_client.cache_clear()
    yield name
    fga_client.cache_clear()
    with connect() as client:
        for s in client.list_stores({"name": name}).stores:
            client.set_store_id(str(s.id))  # pyright: ignore[reportUnknownMemberType]
            client.delete_store()


def test_the_app_reads_the_store_reconcile_keeps(store_name: str, acls: Mapping[str, Acl]) -> None:
    with connect() as admin:
        r = reconcile(admin, store_name, read_model(), tuples(SMALL_ORG, acls))
    client = fga_client()
    assert client.get_store_id() == r.store_id
    assert client.get_authorization_model_id() == r.model_id
    assert can_summarize(client, "m1", "i1")
    assert not can_summarize(client, "i2", "i1")


def test_no_store_fails_closed(store_name: str) -> None:
    with pytest.raises(RuntimeError, match="no OpenFGA store"):
        fga_client()


def test_a_store_without_a_model_fails_closed(store_name: str) -> None:
    with connect() as admin:
        admin.create_store(CreateStoreRequest(name=store_name))
    with pytest.raises(RuntimeError, match="has no model"):
        fga_client()


def test_two_stores_with_the_name_fail_closed(store_name: str) -> None:
    with connect() as admin:
        load(admin, read_model(), [], name=store_name)
        load(admin, read_model(), [], name=store_name)
    with pytest.raises(RuntimeError, match="2 OpenFGA stores"):
        fga_client()


def test_a_restarted_store_is_a_503_then_found_again_by_name(
    store_name: str, acls: Mapping[str, Acl], kb: FakeKB, caplog: pytest.LogCaptureFixture
) -> None:
    """The real fga_client dependency (no override for it). A host restart is played by
    pointing the cached client at ids the server does not know, as a warm Lambda would hold."""
    with connect() as admin:
        reconcile(admin, store_name, read_model(), tuples(SMALL_ORG, acls))
    app.dependency_overrides = {
        kb_client: lambda: kb,
        kb_id: lambda: "kb",
        converse_client: lambda: FakeLlm(),
    }
    try:
        http = TestClient(with_event(app, "m1"))
        assert http.post("/summaries/i1", json={}).status_code == 200
        stale = fga_client()
        stale.set_store_id("01M8W8VM11QEZE3Z1EDYS71XXX")  # pyright: ignore[reportUnknownMemberType]
        stale.set_authorization_model_id(  # pyright: ignore[reportUnknownMemberType]
            "01M8W9J46MC4419BD2EP8ZC163"
        )

        r = http.post("/summaries/i1", json={})
        assert r.status_code == 503 and r.headers["Retry-After"] == "1"
        assert "openfga_store_stale" in caplog.text
        assert fga_client() is not stale  # the cache was cleared
        assert http.post("/summaries/i1", json={}).status_code == 200
    finally:
        app.dependency_overrides = {}
