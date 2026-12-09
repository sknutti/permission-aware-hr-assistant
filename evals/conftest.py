"""Fixtures for the eval gates (gates.py holds `gate`): the local OpenFGA server and the
committed corpus loaded into a fresh store."""

import os
from typing import TYPE_CHECKING

import pytest
from gates import CORPUS, RESULTS, Corpus

from authz.fga import API_URL, connect, load, reachable, read_model
from authz.tuples import tuples
from hr_synth.build import load_acls
from hr_synth.models import Org

if TYPE_CHECKING:
    from collections.abc import Iterator

    from openfga_sdk.sync import OpenFgaClient


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if not RESULTS:
        return
    terminalreporter.section("eval gates")
    for name, value, rule, passed in RESULTS:
        status = "info" if rule == "no gate" else "pass" if passed else "FAIL"
        terminalreporter.write_line(f"{status}  {name}: {value:.4g} ({rule})")


@pytest.fixture(scope="session")
def fga() -> Iterator[OpenFgaClient]:
    """The local OpenFGA server. Skipped without one, except in CI (REQUIRE_OPENFGA=1)."""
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


@pytest.fixture(scope="session")
def corpus(fga: OpenFgaClient) -> Corpus:
    """The committed corpus, loaded into a fresh store that `fga` now points at."""
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    acls = load_acls(CORPUS)
    load(fga, read_model(), tuples(org, acls), name="eval-gates")
    return Corpus(org=org, acls=acls)
