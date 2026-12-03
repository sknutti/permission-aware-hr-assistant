"""GET /employees: whom the caller may summarize, for the page's suggestions.

SMALL_ORG in a real OpenFGA, checked against the oracle for every caller.
"""

import json
import logging
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from authz.testing import SMALL_ORG
from hr_synth.oracle import may_summarize

type Client = Callable[[str | None], TestClient]  # client(caller), from conftest


@pytest.mark.parametrize("caller", [e.id for e in SMALL_ORG.employees])
def test_each_caller_gets_exactly_the_people_they_may_summarize(
    client: Client, caller: str
) -> None:
    r = client(caller).get("/employees")
    assert r.status_code == 200, r.text
    expected = [
        {"id": e.id, "name": e.name, "title": e.title}
        for e in sorted(SMALL_ORG.employees, key=lambda e: e.id)
        if may_summarize(SMALL_ORG, caller, e.id)
    ]
    assert r.json() == expected


def test_no_verified_caller_gets_401(client: Client) -> None:
    assert client(None).get("/employees").status_code == 401


def test_the_log_holds_the_caller_and_a_count_never_names(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="api"):
        assert client("m1").get("/employees").status_code == 200
    (line,) = [json.loads(r.getMessage()) for r in caplog.records if r.name == "api"]
    assert line == {"request_id": "req-1", "caller": "m1", "employees": 3}
