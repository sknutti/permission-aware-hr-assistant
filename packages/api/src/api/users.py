"""Synthetic Cognito users for the deployed API, and a smoke test that signs them in.

    uv run python -m api.users seed  --pool <id>                     [--endpoint-url ...]
    uv run python -m api.users smoke --pool <id> --client <id> --api <url> [--endpoint-url ...]
    uv run python -m api.users smoke --pool <id> --client <id> --invoke <function> ...

`seed` creates four users around one subject, each with their employee id as username (the
claim the API reads, api/identity.py): the subject, their manager, their HR partner, and a peer.
Each gets a fresh random password, set permanent, written to `--users-file` (default
`.cognito-users`; git-ignored, mode 600) and never printed. Running it again resets the passwords.

`smoke` signs each one in (ADMIN_USER_PASSWORD_AUTH, with the caller's IAM credentials) and posts
to /summaries/<subject> with their access token, then once with an ID token and once with none.
It prints usernames and status codes only.

`--invoke <function>` skips API Gateway and invokes the Lambda with the HTTP API event the JWT
authorizer would have passed on: the token's claims, decoded here without verifying them. It is
for Floci, whose authorizer refuses every token (infra/README.md); on AWS use `--api`, which
tests the authorizer too. `--allowed-status` is what an allowed caller should get: 200 on AWS,
500 on Floci, where the request passes authorization and then fails at the missing Knowledge Base.
"""

import argparse
import base64
import contextlib
import functools
import json
import os
import secrets
import string
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, cast

import boto3

from hr_synth.models import Org

if TYPE_CHECKING:
    from collections.abc import Callable

    from mypy_boto3_cognito_idp import CognitoIdentityProviderClient
    from mypy_boto3_lambda import LambdaClient

SUBJECT = "e005"  # has an injected peer-feedback document (the live summary test uses it)
USERS_FILE = Path(".cognito-users")  # git-ignored


class SeedUser(NamedTuple):
    username: str
    role: str  # subject, manager, hr_partner, peer
    allowed: bool  # whether the API lets this user summarize the subject


def pick(org: Org, subject: str = SUBJECT) -> list[SeedUser]:
    """The subject, their manager, their HR partner, and a peer outside their management chain."""
    people = org.by_id()
    me = people[subject]
    if me.reports_to is None or me.hr_partner_id is None:
        raise ValueError(f"{subject} needs a manager and an HR partner")
    peer = next(
        e.id
        for e in org.employees
        if e.peer_group == me.peer_group and e.id not in {subject, me.reports_to}
    )
    return [
        SeedUser(subject, "subject", allowed=True),
        SeedUser(me.reports_to, "manager", allowed=True),
        SeedUser(me.hr_partner_id, "hr_partner", allowed=True),
        SeedUser(peer, "peer", allowed=False),
    ]


def password() -> str:
    """Meets the pool's policy: 14+ characters with each character class."""
    classes = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!#%+-=?@^_"]
    chars = [secrets.choice(c) for c in classes]
    chars += [secrets.choice("".join(classes)) for _ in range(28)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def cognito(endpoint_url: str | None) -> CognitoIdentityProviderClient:
    # boto3-stubs-lite has no overloads on boto3.client: name the type, as hr_synth.bedrock does.
    client = boto3.client("cognito-idp", endpoint_url=endpoint_url)
    return cast("CognitoIdentityProviderClient", client)


def seed(idp: CognitoIdentityProviderClient, pool: str, users: list[SeedUser]) -> dict[str, str]:
    passwords: dict[str, str] = {}
    for u in users:
        pw = password()
        with contextlib.suppress(idp.exceptions.UsernameExistsException):  # reseeding
            idp.admin_create_user(
                UserPoolId=pool, Username=u.username, MessageAction="SUPPRESS", TemporaryPassword=pw
            )
        idp.admin_set_user_password(
            UserPoolId=pool, Username=u.username, Password=pw, Permanent=True
        )
        passwords[u.username] = pw
    return passwords


def write_passwords(passwords: dict[str, str], path: Path = USERS_FILE) -> None:
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text("".join(f"{u}={pw}\n" for u, pw in passwords.items()))


def read_passwords(path: Path = USERS_FILE) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {u: pw for u, pw in pairs}


class Tokens(NamedTuple):
    access: str
    id: str


def sign_in(
    idp: CognitoIdentityProviderClient, pool: str, client: str, username: str, pw: str
) -> Tokens:
    response = idp.admin_initiate_auth(
        UserPoolId=pool,
        ClientId=client,
        AuthFlow="ADMIN_USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": username, "PASSWORD": pw},
    )
    # A challenge (say, a password change) comes back instead of tokens: not a signed-in user.
    result = response.get("AuthenticationResult", {})
    access, id_token = result.get("AccessToken"), result.get("IdToken")
    if access is None or id_token is None:
        raise RuntimeError(f"{username}: no tokens ({response.get('ChallengeName', 'no result')})")
    return Tokens(access, id_token)


type Send = Callable[[str, str | None], int]  # (subject, token) -> HTTP status


def post(api: str, subject: str, token: str | None) -> int:
    request = urllib.request.Request(
        f"{api.rstrip('/')}/summaries/{subject}",
        data=b"{}",
        method="POST",
        headers={"content-type": "application/json"}
        | ({"authorization": f"Bearer {token}"} if token is not None else {}),
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as r:
            return int(r.status)
    except urllib.error.HTTPError as e:
        return int(e.code)


def claims_of(token: str) -> dict[str, str]:
    """A JWT's payload, unverified, with every value a string, as the authorizer passes it."""
    payload = token.split(".")[1]
    decoded: dict[str, Any] = json.loads(
        base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    )
    return {k: v if isinstance(v, str) else json.dumps(v) for k, v in decoded.items()}


def http_api_event(subject: str, claims: dict[str, str] | None) -> dict[str, Any]:
    """The HTTP API (payload 2.0) event for POST /summaries/<subject>; None means no claims."""
    path = f"/summaries/{subject}"
    return {
        "version": "2.0",
        "routeKey": "POST /summaries/{employee_id}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"content-type": "application/json", "host": "smoke.invalid"},
        "requestContext": {
            "http": {
                "method": "POST",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
            },
            "requestId": f"smoke-{secrets.token_hex(4)}",
            "routeKey": "POST /summaries/{employee_id}",
            "stage": "$default",
            "authorizer": {} if claims is None else {"jwt": {"claims": claims, "scopes": None}},
        },
        "pathParameters": {"employee_id": subject},
        "body": "{}",
        "isBase64Encoded": False,
    }


def invoke(fn: LambdaClient, function: str, subject: str, token: str | None) -> int:
    claims = None if token is None else claims_of(token)
    response = fn.invoke(FunctionName=function, Payload=json.dumps(http_api_event(subject, claims)))
    if response.get("FunctionError", ""):  # an unhandled crash, not an HTTP answer
        return 502
    return int(json.loads(response["Payload"].read())["statusCode"])


def smoke(idp: CognitoIdentityProviderClient, send: Send, args: argparse.Namespace) -> int:
    org = Org.model_validate_json((Path(args.corpus) / "org.json").read_text())
    users = pick(org)
    passwords = read_passwords(Path(args.users_file))
    failures = 0
    checks: list[tuple[str, int, int]] = []
    for u in users:
        tokens = sign_in(idp, args.pool, args.client, u.username, passwords[u.username])
        expected = args.allowed_status if u.allowed else 403
        checks.append((f"{u.username} ({u.role})", expected, send(SUBJECT, tokens.access)))
    manager = users[1]
    tokens = sign_in(idp, args.pool, args.client, manager.username, passwords[manager.username])
    checks.append((f"{manager.username} with an ID token", 401, send(SUBJECT, tokens.id)))
    checks.append(("no token", 401, send(SUBJECT, None)))
    for label, expected, got in checks:
        ok = "ok  " if got == expected else "FAIL"
        failures += got != expected
        print(f"{ok} {label}: expected {expected}, got {got}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="api.users")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "smoke"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--pool", required=True)
        cmd.add_argument("--endpoint-url", default=None, help="Floci: http://localhost:4566")
        cmd.add_argument("--corpus", default="corpus")
        cmd.add_argument("--users-file", default=str(USERS_FILE), help="one per target")
        if name == "smoke":
            cmd.add_argument("--client", required=True)
            target = cmd.add_mutually_exclusive_group(required=True)
            target.add_argument("--api", help="the HTTP API's URL: tests the authorizer too")
            target.add_argument("--invoke", metavar="FUNCTION", help="the Lambda, directly (Floci)")
            cmd.add_argument("--allowed-status", type=int, default=200)
    args = parser.parse_args(argv)
    idp = cognito(args.endpoint_url)
    if args.command == "smoke":
        send: Send
        if args.api is not None:
            send = functools.partial(post, args.api)
        else:
            fn = cast("LambdaClient", boto3.client("lambda", endpoint_url=args.endpoint_url))
            send = functools.partial(invoke, fn, args.invoke)
        return smoke(idp, send, args)
    org = Org.model_validate_json((Path(args.corpus) / "org.json").read_text())
    users = pick(org)
    users_file = Path(args.users_file)
    write_passwords(seed(idp, args.pool, users), users_file)
    print(json.dumps({u.username: u.role for u in users}))
    print(f"passwords in {users_file} (mode {oct(os.stat(users_file).st_mode & 0o777)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
