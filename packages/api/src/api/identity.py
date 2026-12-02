"""Who is calling: the employee id from JWT claims that API Gateway has already verified.

API Gateway's JWT authorizer checks the token's signature, issuer, audience and expiry before
the Lambda runs, and passes the verified claims in the event. The API takes Cognito access
tokens, the ones meant for APIs, and reads the caller from `username`: each user is seeded with
their employee id as username, and Cognito never lets a username change. (A custom attribute
would sit in the ID token only, and users can rewrite custom attributes unless the app client
forbids it.) An ID token is refused: it carries `cognito:username` and `token_use` "id".

Mangum hands the event to the app as `scope["aws.event"]`. So the caller comes from there and
nowhere else: never from the request body, a header, or anything the model produces.

There is no local bypass. Without a verified event the caller is unknown, and the API answers
401. Tests inject an event the way Mangum does (see tests/conftest.py).
"""

import re
from typing import Any, cast

from fastapi import HTTPException, Request, status

EMPLOYEE_CLAIM = "username"  # the Cognito username, which is the employee id
EMPLOYEE_ID = re.compile(r"[a-z][a-z0-9]{0,15}")  # e017, m1: no ':' or '#' to forge a tuple


def event_field(request: Request, *path: str) -> object:
    """A field of the Lambda event Mangum put in the scope, or None if any step is missing."""
    node: object = request.scope.get("aws.event")
    for key in path:
        if not isinstance(node, dict):
            return None
        node = cast("dict[str, object]", node).get(key)
    return node


def claims(request: Request) -> dict[str, Any]:
    """The verified claims of an HTTP API (payload 2.0) event, or {} if there are none."""
    node = event_field(request, "requestContext", "authorizer", "jwt", "claims")
    return cast("dict[str, Any]", node) if isinstance(node, dict) else {}


def verified_caller(request: Request) -> str:
    """The calling employee's id. 401 unless the claims are an access token's, with a
    well-formed username."""
    verified = claims(request)
    employee_id = verified.get(EMPLOYEE_CLAIM)
    if (
        verified.get("token_use") != "access"
        or not isinstance(employee_id, str)
        or not EMPLOYEE_ID.fullmatch(employee_id)
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "no verified caller")
    return employee_id
