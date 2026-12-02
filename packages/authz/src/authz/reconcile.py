"""`authz reconcile`: make a named OpenFGA store hold the current model and exactly the desired
tuples (docs/design.md, Managing tuples, rule 4).

The store is found by name, not id. On the Lightsail host (ADR-003) the store lives on
ephemeral disk, so every restart loses it and a new one gets a new id; finding it by name means
nothing has to copy ids between deploys.

Steps, each reported:
1. Find the store by name, or create it. Two stores with the name: stop; we cannot tell
   which one the app reads.
2. If the store's latest model differs from model.json, write model.json as a new version.
3. Read every stored tuple, compare with the desired set, delete what is extra and write what is
   missing. Deletes go first: a run that fails part way leaves less access, never more (rule 2).
   Up to 100 changes go in one Write, which OpenFGA applies whole, so a manager change (one
   delete, one write) lands atomically (rule 3).

--dry-run reports the drift and changes nothing, not even creating the store.
"""

from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, cast

from openfga_sdk.client.models import ClientTuple, ClientWriteRequest
from openfga_sdk.client.models.write_conflict_opts import (
    ClientWriteRequestOnDuplicateWrites,
    ClientWriteRequestOnMissingDeletes,
    ConflictOptions,
)
from openfga_sdk.models import (
    ConsistencyPreference,
    CreateStoreRequest,
    ReadRequestTupleKey,
    WriteAuthorizationModelRequest,
)

from authz.fga import MAX_TUPLES_PER_WRITE
from authz.tuples import Tuple

if TYPE_CHECKING:
    from collections.abc import Iterable

    from openfga_sdk.sync import OpenFgaClient

READ_PAGE_SIZE = 100  # the server's maximum page for Read


class TupleWriter(Protocol):
    """The one OpenFgaClient method `apply` needs; tests pass a recorder."""

    def write(self, body: ClientWriteRequest, options: dict[str, Any] | None = None) -> object: ...


class Drift(NamedTuple):
    missing: list[Tuple]  # desired, not stored: to write
    extra: list[Tuple]  # stored, not desired: to delete


class Reconciled(NamedTuple):
    store_id: str | None  # None only on a dry run against a store that does not exist yet
    model_id: str | None
    created_store: bool
    new_model: bool  # model.json differed from the store's latest model (or there was none)
    drift: Drift
    applied: bool  # False on a dry run


def find_store(client: OpenFgaClient, name: str) -> str | None:
    """The id of the one store with this exact name; None if there is none."""
    ids: list[str] = []
    token = ""  # the server's continuation token; empty on the last page
    while True:
        options: dict[str, Any] = {"name": name}
        if token:
            options["continuation_token"] = token
        page: Any = client.list_stores(options)
        ids += [str(s.id) for s in page.stores if s.name == name]
        token = str(page.continuation_token or "")
        if not token:
            break
    if len(ids) > 1:
        raise RuntimeError(f"{len(ids)} OpenFGA stores are named {name!r}; expected one")
    return ids[0] if ids else None


def _wire(x: object) -> object:
    """A model in the API's own JSON field names, without the empty defaults the server fills
    in, so model.json and a model read back from the server compare equal."""
    if isinstance(x, dict):
        cleaned = {k: _wire(v) for k, v in cast("dict[str, object]", x).items()}
        return {k: v for k, v in cleaned.items() if v not in (None, "", {}, [])}
    if isinstance(x, list):
        return [_wire(v) for v in cast("list[object]", x)]
    return x


def same_model(stored: dict[str, Any], model_json: dict[str, Any]) -> bool:
    keys = ("schema_version", "type_definitions", "conditions")
    return _wire({k: stored.get(k) for k in keys}) == _wire({k: model_json.get(k) for k in keys})


def latest_model(client: OpenFgaClient) -> tuple[str, dict[str, Any]] | None:
    """The store's latest model id and the model, in wire form; None if it has none."""
    # The SDK's response models are unannotated: Any, then pinned with str() and the dict type.
    response: Any = client.read_latest_authorization_model()
    model: Any = response.authorization_model
    if model is None:
        return None
    wire: dict[str, Any] = model.to_dict(serialize=True)
    return str(model.id), wire


def write_model(client: OpenFgaClient, model_json: dict[str, Any]) -> str:
    request = WriteAuthorizationModelRequest(
        schema_version=model_json["schema_version"],
        type_definitions=model_json["type_definitions"],
        conditions=model_json.get("conditions"),
    )
    return str(client.write_authorization_model(request).authorization_model_id)


def stored_tuples(client: OpenFgaClient) -> set[Tuple]:
    """Every tuple in the store, read at higher consistency so a recent write is not missed."""
    found: set[Tuple] = set()
    token = ""  # the server's continuation token; empty on the last page
    while True:
        options: dict[str, Any] = {
            "page_size": READ_PAGE_SIZE,
            "consistency": ConsistencyPreference.HIGHER_CONSISTENCY,
        }
        if token:
            options["continuation_token"] = token
        page: Any = client.read(ReadRequestTupleKey(), options)
        keys = [t.key for t in page.tuples]
        found |= {Tuple(str(k.user), str(k.relation), str(k.object)) for k in keys}
        token = str(page.continuation_token or "")
        if not token:
            return found


def drift(desired: Iterable[Tuple], stored: Iterable[Tuple]) -> Drift:
    want, have = set(desired), set(stored)
    return Drift(missing=sorted(want - have), extra=sorted(have - want))


def apply(client: TupleWriter, d: Drift) -> None:
    """Deletes, then writes, at most 100 changes per Write. A tuple someone else wrote or
    deleted since the read is not an error: the store already says what we wanted."""
    changes = [(t, False) for t in d.extra] + [(t, True) for t in d.missing]
    conflict = ConflictOptions(
        on_duplicate_writes=ClientWriteRequestOnDuplicateWrites.IGNORE,
        on_missing_deletes=ClientWriteRequestOnMissingDeletes.IGNORE,
    )
    options: dict[str, Any] = {"conflict": conflict}  # the SDK's annotation omits it
    for i in range(0, len(changes), MAX_TUPLES_PER_WRITE):
        batch = changes[i : i + MAX_TUPLES_PER_WRITE]
        writes = [ClientTuple(t.user, t.relation, t.object) for t, w in batch if w]
        deletes = [ClientTuple(t.user, t.relation, t.object) for t, w in batch if not w]
        client.write(ClientWriteRequest(writes=writes or None, deletes=deletes or None), options)


def reconcile(
    client: OpenFgaClient,
    name: str,
    model_json: dict[str, Any],
    desired: Iterable[Tuple],
    *,
    dry_run: bool = False,
) -> Reconciled:
    """Bring the named store to model_json and the desired tuples; the client is left pointed
    at the store and its latest model."""
    store_id = find_store(client, name)
    created = store_id is None
    if store_id is None:
        if dry_run:
            return Reconciled(None, None, True, True, drift(desired, ()), applied=False)
        store_id = str(client.create_store(CreateStoreRequest(name=name)).id)
    client.set_store_id(store_id)  # pyright: ignore[reportUnknownMemberType]

    latest = latest_model(client)
    new_model = latest is None or not same_model(latest[1], model_json)
    model_id = latest[0] if latest is not None else None
    if new_model and not dry_run:
        model_id = write_model(client, model_json)
    if model_id is not None:
        client.set_authorization_model_id(model_id)  # pyright: ignore[reportUnknownMemberType]

    d = drift(desired, stored_tuples(client))
    if not dry_run:
        apply(client, d)
    return Reconciled(store_id, model_id, created, new_model, d, applied=not dry_run)
