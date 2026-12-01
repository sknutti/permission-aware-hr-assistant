import os
from typing import TYPE_CHECKING

import pytest

from authz.fga import API_URL, connect, reachable

if TYPE_CHECKING:
    from collections.abc import Iterator

    from openfga_sdk.sync import OpenFgaClient


@pytest.fixture(scope="module")
def fga() -> Iterator[OpenFgaClient]:
    """A client for the local OpenFGA server. Skipped without a server, except in CI
    (REQUIRE_OPENFGA=1), where a missing server must fail, not pass."""
    if not reachable():
        message = f"OpenFGA not reachable at {API_URL}"
        if os.environ.get("REQUIRE_OPENFGA") == "1":
            pytest.fail(message)
        pytest.skip(message)
    client = connect()
    try:
        yield client
    finally:
        client.close()
