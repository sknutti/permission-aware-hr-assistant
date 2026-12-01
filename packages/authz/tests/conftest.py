import urllib.request
from typing import TYPE_CHECKING

import pytest

from authz.fga import API_URL, connect

if TYPE_CHECKING:
    from collections.abc import Iterator

    from openfga_sdk.sync import OpenFgaClient


def _reachable() -> bool:
    try:
        with urllib.request.urlopen(f"{API_URL}/healthz", timeout=1) as r:
            return bool(r.status == 200)
    except OSError:
        return False


@pytest.fixture
def fga() -> Iterator[OpenFgaClient]:
    """A client for the local OpenFGA server; each test loads its own store."""
    if not _reachable():
        pytest.skip(f"OpenFGA not reachable at {API_URL}")
    client = connect()
    try:
        yield client
    finally:
        client.close()
