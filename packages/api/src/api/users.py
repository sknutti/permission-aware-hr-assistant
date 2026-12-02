"""Synthetic Cognito users for the deployed API, and a smoke test that signs them in.

    uv run python -m api.users seed  --pool <id>                     [--endpoint-url ...]
    uv run python -m api.users smoke --pool <id> --client <id> --api <url> [--endpoint-url ...]

`seed` creates four users around one subject, each with their employee id as username (the
claim the API reads, api/identity.py): the subject, their manager, their HR partner, and a peer.
Each gets a fresh random password, set permanent, written to `.cognito-users` (git-ignored,
mode 600) and never printed. Running it again resets the passwords.

`smoke` signs each one in (ADMIN_USER_PASSWORD_AUTH, with the caller's IAM credentials) and posts
to /summaries/<subject> with their access token, then once with an ID token and once with none.
It prints usernames and status codes only.
"""

import argparse
import contextlib
import json
import os
import secrets
import string
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

import boto3

from hr_synth.models import Org

if TYPE_CHECKING:
    from mypy_boto3_cognito_idp import CognitoIdentityProviderClient

SUBJECT = "e005"  # has an injected peer-feedback document (the live summary test uses it)
USERS_FILE = Path(".cognito-users")  # git-ignored


class SeedUser(NamedTuple):
    username: str
    role: str  # subject, manager, hr_partner, peer
    expected: int  # the API's answer when this user asks about the subject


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
        SeedUser(subject, "subject", 200),
        SeedUser(me.reports_to, "manager", 200),
        SeedUser(me.hr_partner_id, "hr_partner", 200),
        SeedUser(peer, "peer", 403),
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


def smoke(idp: CognitoIdentityProviderClient, args: argparse.Namespace) -> int:
    org = Org.model_validate_json((Path(args.corpus) / "org.json").read_text())
    users = pick(org)
    passwords = read_passwords()
    failures = 0
    checks: list[tuple[str, int, int]] = []
    for u in users:
        tokens = sign_in(idp, args.pool, args.client, u.username, passwords[u.username])
        status = post(args.api, SUBJECT, tokens.access)
        checks.append((f"{u.username} ({u.role})", u.expected, status))
    manager = users[1]
    tokens = sign_in(idp, args.pool, args.client, manager.username, passwords[manager.username])
    checks.append((f"{manager.username} with an ID token", 401, post(args.api, SUBJECT, tokens.id)))
    checks.append(("no token", 401, post(args.api, SUBJECT, None)))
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
        if name == "smoke":
            cmd.add_argument("--client", required=True)
            cmd.add_argument("--api", required=True)
    args = parser.parse_args(argv)
    idp = cognito(args.endpoint_url)
    if args.command == "smoke":
        return smoke(idp, args)
    org = Org.model_validate_json((Path(args.corpus) / "org.json").read_text())
    users = pick(org)
    write_passwords(seed(idp, args.pool, users))
    print(json.dumps({u.username: u.role for u in users}))
    print(f"passwords in {USERS_FILE} (mode {oct(os.stat(USERS_FILE).st_mode & 0o777)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
