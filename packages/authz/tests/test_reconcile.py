"""`authz reconcile` against a real OpenFGA server. Skipped without one (except in CI)."""

import copy
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from openfga_sdk.client.models import ClientTuple

from authz.agreement import agreement, summary_agreement
from authz.fga import connect, load, read_model
from authz.reconcile import Drift, apply, find_store, reconcile, stored_tuples
from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import Tuple, employee, tuples

if TYPE_CHECKING:
    from collections.abc import Iterator

    from openfga_sdk.client.models import ClientWriteRequest
    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.models import Org

ACLS = every_visibility(SMALL_ORG)
DESIRED = tuples(SMALL_ORG, ACLS)


@pytest.fixture
def name(fga: OpenFgaClient) -> Iterator[str]:
    """A store name no other test uses; every store with it is deleted afterwards."""
    store_name = f"test-reconcile-{uuid.uuid4().hex[:8]}"
    yield store_name
    with connect() as client:
        for s in client.list_stores({"name": store_name}).stores:
            client.set_store_id(str(s.id))  # pyright: ignore[reportUnknownMemberType]
            client.delete_store()


def _moved(org: Org, emp_id: str, manager: str) -> Org:
    employees = tuple(
        e.model_copy(update={"reports_to": manager}) if e.id == emp_id else e for e in org.employees
    )
    return org.model_copy(update={"employees": employees})


def test_a_first_run_creates_the_store_and_matches_the_oracle(
    fga: OpenFgaClient, name: str
) -> None:
    r = reconcile(fga, name, read_model(), DESIRED)
    assert r.created_store and r.new_model and r.applied
    assert r.drift.missing == sorted(DESIRED) and r.drift.extra == []
    assert find_store(fga, name) == r.store_id
    assert stored_tuples(fga) == set(DESIRED)
    assert agreement(fga, SMALL_ORG, ACLS).disagreements == []
    assert summary_agreement(fga, SMALL_ORG) == []


def test_a_second_run_changes_nothing(fga: OpenFgaClient, name: str) -> None:
    first = reconcile(fga, name, read_model(), DESIRED)
    again = reconcile(fga, name, read_model(), DESIRED)
    assert (again.store_id, again.model_id) == (first.store_id, first.model_id)
    assert not again.created_store and not again.new_model
    assert again.drift == Drift([], [])


def test_drift_is_reported_then_repaired(fga: OpenFgaClient, name: str) -> None:
    reconcile(fga, name, read_model(), DESIRED)
    lost = Tuple(employee("m1"), "manager", employee("i1"))
    planted = Tuple(employee("j1"), "manager", employee("i1"))  # a grant nobody made
    fga.delete_tuples([ClientTuple(*lost)])
    fga.write_tuples([ClientTuple(*planted)])

    dry = reconcile(fga, name, read_model(), DESIRED, dry_run=True)
    assert dry.drift == Drift(missing=[lost], extra=[planted]) and not dry.applied
    assert lost not in stored_tuples(fga)  # the dry run changed nothing

    fixed = reconcile(fga, name, read_model(), DESIRED)
    assert fixed.drift == Drift(missing=[lost], extra=[planted])
    assert stored_tuples(fga) == set(DESIRED)


def test_a_manager_change_is_one_delete_and_one_write(fga: OpenFgaClient, name: str) -> None:
    reconcile(fga, name, read_model(), DESIRED)
    moved = _moved(SMALL_ORG, "i1", "m2")
    r = reconcile(fga, name, read_model(), tuples(moved, ACLS))
    assert r.drift == Drift(
        missing=[Tuple(employee("m2"), "manager", employee("i1"))],
        extra=[Tuple(employee("m1"), "manager", employee("i1"))],
    )
    assert agreement(fga, moved, ACLS).disagreements == []  # m2 gains i1, m1 loses i1
    assert summary_agreement(fga, moved) == []


def test_a_changed_model_is_written_as_a_new_version(fga: OpenFgaClient, name: str) -> None:
    old = copy.deepcopy(read_model())
    emp: dict[str, Any] = next(t for t in old["type_definitions"] if t["type"] == "employee")
    del emp["relations"]["can_summarize"]
    load(fga, old, DESIRED, name=name)

    r = reconcile(fga, name, read_model(), DESIRED)
    assert r.new_model and not r.created_store and r.drift == Drift([], [])
    assert summary_agreement(fga, SMALL_ORG) == []  # the client now reads the new model
    assert not reconcile(fga, name, read_model(), DESIRED).new_model


def test_a_dry_run_on_a_missing_store_creates_nothing(fga: OpenFgaClient, name: str) -> None:
    r = reconcile(fga, name, read_model(), DESIRED, dry_run=True)
    assert r.store_id is None and r.created_store and len(r.drift.missing) == len(DESIRED)
    assert find_store(fga, name) is None


def test_two_stores_with_the_name_stop_the_run(fga: OpenFgaClient, name: str) -> None:
    load(fga, read_model(), [], name=name)
    load(fga, read_model(), [], name=name)
    with pytest.raises(RuntimeError, match="2 OpenFGA stores"):
        reconcile(fga, name, read_model(), DESIRED)


class _Recorder:
    def __init__(self) -> None:
        self.requests: list[ClientWriteRequest] = []

    def write(self, body: ClientWriteRequest, options: dict[str, Any] | None = None) -> None:
        self.requests.append(body)


def test_deletes_go_first_and_no_write_holds_more_than_100_changes() -> None:
    extra = [Tuple(employee(f"x{i}"), "manager", employee("i1")) for i in range(150)]
    missing = [Tuple(employee(f"y{i}"), "manager", employee("i1")) for i in range(30)]
    recorder = _Recorder()
    apply(recorder, Drift(missing=missing, extra=extra))
    sizes = [(len(r.deletes or []), len(r.writes or [])) for r in recorder.requests]
    assert sizes == [(100, 0), (50, 30)]
