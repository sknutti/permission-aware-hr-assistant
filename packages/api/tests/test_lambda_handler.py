"""The Lambda entry point, fed an HTTP API (payload 2.0) event as API Gateway sends it."""

import base64
import json
import logging
import subprocess
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from api.lambda_handler import handler
from api.users import claims_of, http_api_event

if TYPE_CHECKING:
    from mangum.types import LambdaCognitoIdentity, LambdaMobileClientContext

type Client = Callable[[str | None], TestClient]


class _Context:
    """What Lambda passes as the context; Mangum reads none of it for an HTTP API event."""

    function_name = "pa-hr-api"
    function_version = "$LATEST"
    invoked_function_arn = "arn:aws:lambda:us-east-1:000000000000:function:pa-hr-api"
    memory_limit_in_mb = 512
    aws_request_id = "lambda-req-1"
    log_group_name = "/aws/lambda/pa-hr-api"
    log_stream_name = "stream"
    identity: LambdaCognitoIdentity | None = None
    client_context: LambdaMobileClientContext | None = None

    def get_remaining_time_in_millis(self) -> int:
        return 30_000


def _event(claims: dict[str, str] | None, employee_id: str = "i1") -> dict[str, Any]:
    authorizer = {} if claims is None else {"jwt": {"claims": claims, "scopes": None}}
    return {
        "version": "2.0",
        "routeKey": "POST /summaries/{employee_id}",
        "rawPath": f"/summaries/{employee_id}",
        "rawQueryString": "",
        "headers": {"content-type": "application/json", "host": "api.example.com"},
        "requestContext": {
            "accountId": "000000000000",
            "apiId": "api",
            "domainName": "api.example.com",
            "http": {
                "method": "POST",
                "path": f"/summaries/{employee_id}",
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "gw-req-1",
            "routeKey": "POST /summaries/{employee_id}",
            "stage": "$default",
            "authorizer": authorizer,
        },
        "pathParameters": {"employee_id": employee_id},
        "body": "{}",
        "isBase64Encoded": False,
    }


def _access(username: str) -> dict[str, str]:
    return {"username": username, "token_use": "access", "client_id": "app-client"}


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        (_access("m1"), 200),  # manager
        (_access("i2"), 403),  # peer
        ({"cognito:username": "m1", "token_use": "id"}, 401),  # an ID token
        (None, 401),  # no authorizer at all
    ],
)
def test_the_handler_answers_an_api_gateway_event(
    client: Client, claims: dict[str, str] | None, expected: int
) -> None:
    client("m1")  # installs the dependency overrides (fakes for the KB and the model)
    response = handler(_event(claims), _Context())
    assert response["statusCode"] == expected, response["body"]
    if expected == 200:
        assert json.loads(response["body"])["employee_id"] == "i1"


def test_the_log_line_joins_the_access_log_and_the_lambda_platform_lines(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """API Gateway's request id joins the access log; Lambda's joins the START, END and REPORT
    lines, the only lines a timeout or a crash leaves."""
    client("m1")  # installs the dependency overrides (fakes for the KB and the model)
    with caplog.at_level(logging.INFO, logger="api"):
        response = handler(_event(_access("i2")), _Context())  # a peer: 403, one log line
    assert response["statusCode"] == 403
    (line,) = [json.loads(r.getMessage()) for r in caplog.records if r.name == "api"]
    assert line["request_id"] == "gw-req-1"
    assert line["lambda_request_id"] == "lambda-req-1"


def _get_document(claims: dict[str, str], doc_id: str) -> dict[str, Any]:
    """The same event shape for GET /documents/{doc_id}."""
    event = _event(claims)
    route = "GET /documents/{doc_id}"
    event |= {"routeKey": route, "rawPath": f"/documents/{doc_id}", "body": None}
    event["pathParameters"] = {"doc_id": doc_id}
    event["requestContext"] |= {"routeKey": route}
    event["requestContext"]["http"] |= {"method": "GET", "path": f"/documents/{doc_id}"}
    return event


@pytest.mark.parametrize(("caller", "expected"), [("m1", 200), ("i2", 403)])
def test_the_handler_serves_a_source_document_to_a_viewer_only(
    client: Client, caller: str, expected: int
) -> None:
    client("m1")  # installs the dependency overrides (a fake corpus)
    doc = "i1-manager_chain-by-m1"  # m1 manages i1; i2, a peer, may not view it
    response = handler(_get_document(_access(caller), doc), _Context())
    assert response["statusCode"] == expected, response["body"]
    if expected == 200:
        assert json.loads(response["body"]) == {"doc_id": doc, "text": f"source of {doc}"}


# Left out of the Lambda zip (scripts/package_lambda.sh prunes them): the twin and the generator.
NOT_IN_LAMBDA = ("lancedb", "pyarrow", "numpy", "faker", "tqdm")


def test_the_handler_imports_nothing_the_lambda_zip_leaves_out() -> None:
    code = "import sys, api.lambda_handler; print(' '.join(sorted(sys.modules)))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = {m.split(".")[0] for m in out.stdout.split()}
    assert loaded.isdisjoint(NOT_IN_LAMBDA), loaded & set(NOT_IN_LAMBDA)


def test_the_handler_logs_info_lines() -> None:
    """Python's root logger drops INFO, and Lambda keeps that default: without a level on the
    'api' logger, every allow and deny line is lost and only warnings reach CloudWatch."""
    code = "import logging, api.lambda_handler; print(logging.getLogger('api').getEffectiveLevel())"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert int(out.stdout) == logging.INFO


def _token(payload: dict[str, object]) -> str:
    """An unsigned JWT: the smoke test's direct invoke only decodes the payload."""
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"e30.{body}.sig"


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        (_token({"username": "m1", "token_use": "access", "exp": 1}), 200),
        (_token({"username": "i2", "token_use": "access", "exp": 1}), 403),
        (_token({"cognito:username": "m1", "token_use": "id", "exp": 1}), 401),
        (None, 401),
    ],
)
def test_the_smoke_tests_direct_invoke_event_reaches_the_handler(
    client: Client, token: str | None, expected: int
) -> None:
    client("m1")  # installs the dependency overrides (fakes for the KB and the model)
    claims = None if token is None else claims_of(token)
    response = handler(http_api_event("i1", claims), _Context())
    assert response["statusCode"] == expected, response["body"]


def test_claims_reach_the_app_as_strings_as_the_authorizer_passes_them() -> None:
    assert claims_of(_token({"username": "m1", "exp": 1, "scope": ["a"]})) == {
        "username": "m1",
        "exp": "1",
        "scope": '["a"]',
    }
