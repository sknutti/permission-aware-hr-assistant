"""Talk to an OpenFGA server: create a store, write the model and tuples, list and check.

The model is model.fga beside this file, compiled to model.json (the SDK takes JSON only):

    cd packages/authz/src/authz && fga model transform --file model.fga > model.json

Both ship inside the package, so they are found wherever it is installed.
"""

import json
import urllib.request
from importlib.resources import files
from typing import TYPE_CHECKING, Any, NamedTuple

from openfga_sdk.client.configuration import ClientConfiguration
from openfga_sdk.client.models import (
    ClientBatchCheckItem,
    ClientBatchCheckRequest,
    ClientListObjectsRequest,
    ClientTuple,
)
from openfga_sdk.credentials import CredentialConfiguration, Credentials
from openfga_sdk.models import (
    ConsistencyPreference,
    CreateStoreRequest,
    WriteAuthorizationModelRequest,
)
from openfga_sdk.sync import OpenFgaClient

from authz.tuples import Tuple, document, employee

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

API_URL = "http://localhost:8080"
STORE_NAME = "hr-assistant"  # the deployed store; `authz reconcile` keeps it current
MAX_TUPLES_PER_WRITE = 100  # the server's MaxTuplesPerWrite
MAX_CHECKS_PER_BATCH = 50  # the server's MaxChecksPerBatchCheck
LIST_OBJECTS_MAX_RESULTS = 1000  # the server's ListObjectsMaxResults


class Store(NamedTuple):
    store_id: str
    model_id: str


def reachable(api_url: str = API_URL) -> bool:
    try:
        with urllib.request.urlopen(f"{api_url}/healthz", timeout=1) as r:
            return bool(r.status == 200)
    except OSError:
        return False


def connect(api_url: str = API_URL, api_token: str = "") -> OpenFgaClient:
    """A client for the server at api_url. api_token is the preshared key a deployed server
    requires (ADR-003), sent as a bearer token; empty for the local server, which needs none."""
    credentials = (
        Credentials(method="api_token", configuration=CredentialConfiguration(api_token=api_token))
        if api_token
        else None
    )
    return OpenFgaClient(ClientConfiguration(api_url=api_url, credentials=credentials))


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
    # HIGHER_CONSISTENCY skips OpenFGA's caches: this is the authoritative check, so it must
    # see the latest tuples (a revoked manager loses access now, not when a cache expires).
    response = client.batch_check(
        ClientBatchCheckRequest(checks=items),
        options={
            "max_batch_size": MAX_CHECKS_PER_BATCH,
            "consistency": ConsistencyPreference.HIGHER_CONSISTENCY,
        },
    )
    answers: dict[int, bool] = {}
    for r in response.result:
        if r.error is not None:
            raise RuntimeError(f"check {checks[int(r.correlation_id)]} failed: {r.error}")
        answers[int(r.correlation_id)] = bool(r.allowed)
    return [answers[i] for i in range(len(checks))]


def list_viewable(client: OpenFgaClient, employee_id: str) -> list[str]:
    """The ids of every document the employee may view, for the pre-filter.

    Not the authorization: OpenFGA may cut ListObjects short at its deadline, returning fewer
    documents (a missed result, never a leak), and the after-check decides what is shown.
    Raises at the server's result cap, where the list is certainly truncated."""
    request = ClientListObjectsRequest(
        user=employee(employee_id), relation="viewer", type="document"
    )
    objects = [str(o) for o in client.list_objects(request).objects]
    if len(objects) >= LIST_OBJECTS_MAX_RESULTS:
        raise RuntimeError(f"ListObjects hit its {LIST_OBJECTS_MAX_RESULTS}-result cap")
    return sorted(o.removeprefix("document:") for o in objects)


def list_summarizable(client: OpenFgaClient, employee_id: str) -> list[str]:
    """The ids of every employee whose summary the employee may request: themselves, everyone
    below them, and everyone they are HR partner for. For suggestions, not the authorization:
    POST /summaries checks `can_summarize` itself. Raises at the server's result cap."""
    request = ClientListObjectsRequest(
        user=employee(employee_id), relation="can_summarize", type="employee"
    )
    objects = [str(o) for o in client.list_objects(request).objects]
    if len(objects) >= LIST_OBJECTS_MAX_RESULTS:
        raise RuntimeError(f"ListObjects hit its {LIST_OBJECTS_MAX_RESULTS}-result cap")
    return sorted(o.removeprefix("employee:") for o in objects)


def viewable(client: OpenFgaClient, employee_id: str, doc_ids: Iterable[str]) -> set[str]:
    """The subset of doc_ids the employee may view: the after-check."""
    docs = sorted(set(doc_ids))
    checks = [Tuple(employee(employee_id), "viewer", document(d)) for d in docs]
    return {d for d, ok in zip(docs, check_all(client, checks), strict=True) if ok}


def can_summarize(client: OpenFgaClient, user_id: str, subject_id: str) -> bool:
    """May the user ask for a summary of the subject's feedback? Read at higher consistency,
    like every authorization check."""
    (ok,) = check_all(client, [Tuple(employee(user_id), "can_summarize", employee(subject_id))])
    return ok
