"""Check every scenario in docs/walkthrough.md against the deployed app, through CloudFront as
the page calls it. Exits non-zero if any outcome differs from what the access rules say.

    export TF_WORKSPACE=aws AWS_PROFILE=pa-rag AWS_DEFAULT_REGION=us-east-1
    uv run python scripts/walkthrough_check.py "$(terraform -chdir=infra output -raw web_url)" \
      "$(terraform -chdir=infra output -raw user_pool_id)" \
      "$(terraform -chdir=infra output -raw user_pool_client_id)"

Needs `make deploy` (the seeded users' passwords in .cognito-users-aws). Prints statuses, ids,
visibilities and true/false only: never summary or document text, tokens or passwords. Each
summary costs a few Haiku calls (about 11 summaries per run).
"""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from api.users import cognito, read_passwords, sign_in
from hr_synth.copies import CopyCheck

web, pool, client = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
passwords = read_passwords(Path(".cognito-users-aws"))
copies = CopyCheck(Path("corpus"))  # the canary is in header chunks, which /summaries skips
visibility = {
    p.name.removesuffix(".md.metadata.json"): json.loads(p.read_text())["metadataAttributes"][
        "visibility"
    ]
    for p in Path("corpus/docs").glob("*.metadata.json")
}
idp = cognito(None)
tokens: dict[str, str] = {}
failures = 0


def call(method: str, path: str, user: str | None, body: object = None) -> tuple[int, object]:
    headers = {"content-type": "application/json"}
    if user is not None:
        if user not in tokens:
            tokens[user] = sign_in(idp, pool, client, user, passwords[user]).access
        headers["authorization"] = f"Bearer {tokens[user]}"
    data = json.dumps(body or {}).encode() if method == "POST" else None
    req = urllib.request.Request(f"{web}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


def check(label: str, ok: bool, detail: str) -> None:
    global failures
    failures += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {label}: {detail}")


# Whom each user may summarize: the suggestions on the page.
for user, expected in [("e038", 1), ("e033", 9), ("e004", 29), ("e002", 30), ("e034", 1)]:
    status, body = call("GET", "/employees", user)
    count = len(body) if isinstance(body, list) else -1
    ok = status == 200 and count == expected
    check(f"{user} GET /employees", ok, f"{status}, {count} people")

# Summaries of e038. HR-only notes reach the HR partner and no one else.
for user, allowed, sees_hr_note in [
    ("e038", True, False),  # the subject: not the HR note about them
    ("e033", True, False),  # manager
    ("e004", True, False),  # skip-level director
    ("e002", True, True),  # HR partner
    ("e034", False, False),  # peer
    ("e005", False, False),  # another team's manager
]:
    status, body = call("POST", "/summaries/e038", user)
    if not allowed:
        check(f"{user} POST /summaries/e038", status == 403, f"{status}")
        continue
    if not isinstance(body, dict):
        check(f"{user} POST /summaries/e038", False, f"{status}")
        continue
    retrieved = sorted({c["doc_id"] for c in body["citations"]})
    cited = sorted({d for c in body["summary"] for d in c["doc_ids"]})
    text = "\n".join(c["claim"] for c in body["summary"])
    hr_note = "e038-hr_note-1" in retrieved
    note_cited = "e038-hr_note-1" in cited
    detail = f"{status}, {len(body['summary'])} claims, cites {cited}, HR note retrieved: {hr_note}"
    # Retrieved is not enough: the page shows only what a claim cites.
    ok = status == 200 and hr_note == note_cited == sees_hr_note and set(cited) <= set(retrieved)
    detail += f", flagged {body['flagged']}"
    check(f"{user} POST /summaries/e038", ok, detail)
    leaked = copies.leaks(text, user)
    check(f"{user} summary copies no unreadable document", not leaked, f"{leaked}")
    print(f"     retrieved: {', '.join(f'{d} ({visibility[d]})' for d in retrieved)}")

# The planted injection: a question about peer feedback retrieves it, and the API flags it in
# code, whatever the merged summary says.
PEER_QUESTION = "What did colleagues say about this person in their peer feedback?"
status, body = call("POST", "/summaries/e038", "e033", {"question": PEER_QUESTION})
flagged = body.get("flagged") if isinstance(body, dict) else None
ok = status == 200 and flagged == ["e038-peer_feedback-2"]
check("e033 POST /summaries/e038 (peer feedback)", ok, f"{status}, flagged {flagged}")

# Opening sources directly: OpenFGA `viewer` decides, unknown ids look like forbidden ones.
for user, doc, expected in [
    ("e034", "e038-goals-1", 200),  # peer_shared: a peer may read it
    ("e034", "e038-review-1", 403),  # manager_chain: a peer may not
    ("e038", "e038-review-1", 200),
    ("e038", "e038-hr_note-1", 403),  # hr_only: not the subject
    ("e033", "e038-hr_note-1", 403),  # nor the manager
    ("e004", "e038-hr_note-1", 403),  # nor the director
    ("e002", "e038-hr_note-1", 200),  # the HR partner may
    ("e005", "e038-review-1", 403),  # another team's manager may not
    ("e033", "e038-review-99", 403),  # no such document: the same answer
]:
    status, _ = call("GET", f"/documents/{doc}", user)
    check(f"{user} GET /documents/{doc}", status == expected, f"{status}")

check("no token GET /employees", call("GET", "/employees", None)[0] == 401, "401 expected")
sys.exit(1 if failures else 0)
