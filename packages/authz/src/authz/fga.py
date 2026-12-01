"""Talk to an OpenFGA server: create a store, write the model and tuples, check in bulk.

The model is model.fga beside this file, compiled to model.json (the SDK takes JSON only):

    cd packages/authz/src/authz && fga model transform --file model.fga > model.json

Both ship inside the package, so they are found wherever it is installed.
"""

import json
from importlib.resources import files
from typing import TYPE_CHECKING, Any, NamedTuple

from openfga_sdk.client.configuration import ClientConfiguration
from openfga_sdk.client.models import ClientBatchCheckItem, ClientBatchCheckRequest, ClientTuple
from openfga_sdk.models import CreateStoreRequest, WriteAuthorizationModelRequest
from openfga_sdk.sync import OpenFgaClient

if TYPE_CHECKING:
    from collections.abc import Sequence

    from authz.tuples import Tuple

API_URL = "http://localhost:8080"
MAX_TUPLES_PER_WRITE = 100  # the server's MaxTuplesPerWrite
MAX_CHECKS_PER_BATCH = 50  # the server's MaxChecksPerBatchCheck


class Store(NamedTuple):
    store_id: str
    model_id: str


def connect(api_url: str = API_URL) -> OpenFgaClient:
    return OpenFgaClient(ClientConfiguration(api_url=api_url))


def read_model() -> dict[str, Any]:
    """The compiled model, as the SDK wants it."""
    model: dict[str, Any] = json.loads(files("authz").joinpath("model.json").read_text())
    return model


def load(
    client: OpenFgaClient, model_json: dict[str, Any], tuples: Sequence[Tuple], name: str
) -> Store:
    """A new store holding the model and every tuple; the client is pointed at it."""
    # The SDK leaves these unannotated: str() pins the ids' types, and the setters' value
    # parameter is untyped (hence the ignores).
    store_id = str(client.create_store(CreateStoreRequest(name=name)).id)
    client.set_store_id(store_id)  # pyright: ignore[reportUnknownMemberType]
    model = WriteAuthorizationModelRequest(
        schema_version=model_json["schema_version"],
        type_definitions=model_json["type_definitions"],
        conditions=model_json.get("conditions"),
    )
    model_id = str(client.write_authorization_model(model).authorization_model_id)
    client.set_authorization_model_id(model_id)  # pyright: ignore[reportUnknownMemberType]
    for i in range(0, len(tuples), MAX_TUPLES_PER_WRITE):
        batch = tuples[i : i + MAX_TUPLES_PER_WRITE]
        # One request per batch: the SDK's default transaction mode sends a call as one write.
        client.write_tuples(
            [ClientTuple(user=t.user, relation=t.relation, object=t.object) for t in batch]
        )
    return Store(store_id, model_id)


def check_all(client: OpenFgaClient, checks: Sequence[Tuple]) -> list[bool]:
    """Answers in the order asked. Raises if the server reports an error for any check:
    an errored check is not a 'no'."""
    items = [
        ClientBatchCheckItem(
            user=c.user, relation=c.relation, object=c.object, correlation_id=str(i)
        )
        for i, c in enumerate(checks)
    ]
    response = client.batch_check(
        ClientBatchCheckRequest(checks=items), options={"max_batch_size": MAX_CHECKS_PER_BATCH}
    )
    answers: dict[int, bool] = {}
    for r in response.result:
        if r.error is not None:
            raise RuntimeError(f"check {checks[int(r.correlation_id)]} failed: {r.error}")
        answers[int(r.correlation_id)] = bool(r.allowed)
    return [answers[i] for i in range(len(checks))]
