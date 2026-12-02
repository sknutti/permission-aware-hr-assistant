"""The `authz` command.

`authz agree`: load the corpus into a fresh OpenFGA store, check every employee x document
pair against the oracle, print each disagreement. Exits 1 if there is any.

`authz reconcile`: bring the named store (hr-assistant by default) to model.json and the
corpus's tuples, printing every change. With --dry-run it changes nothing and exits 1 if there
is drift, for a nightly check.
"""

import argparse
import os
from collections import Counter
from pathlib import Path

from authz.agreement import agreement
from authz.fga import API_URL, STORE_NAME, connect, load, read_model
from authz.reconcile import Reconciled, reconcile
from authz.tuples import tuples
from hr_synth.build import load_acls
from hr_synth.models import Org

MAX_LISTED = 50  # changes printed one per line; past this, counts by relation only


def agree(corpus: Path, api_url: str) -> int:
    org = Org.model_validate_json((corpus / "org.json").read_text())
    acls = load_acls(corpus)
    all_tuples = tuples(org, acls)
    with connect(api_url) as client:
        store = load(client, read_model(), all_tuples, name=f"hr-seed-{org.seed}")
        print(f"store {store.store_id}, model {store.model_id}, {len(all_tuples)} tuples")
        result = agreement(client, org, acls)
    for d in result.disagreements:
        print(f"  {d.employee_id} {d.doc_id} ({d.visibility}): oracle {d.oracle}, openfga {d.fga}")
    agreed = result.pairs - len(result.disagreements)
    print(
        f"{agreed} of {result.pairs} pairs agree ({result.allowed} allowed by the oracle); "
        f"{len(result.disagreements)} disagreements"
    )
    return 1 if result.disagreements else 0


def report(r: Reconciled, store: str) -> None:
    verb = "would" if not r.applied else "did"
    print(f"store {store}: {r.store_id or '(none)'}{' (new)' if r.created_store else ''}")
    new_model = f" ({verb} write a new version)" if r.new_model else ""
    print(f"model: {r.model_id or '(none)'}{new_model}")
    changes = [("-", t) for t in r.drift.extra] + [("+", t) for t in r.drift.missing]
    if len(changes) <= MAX_LISTED:
        for sign, t in changes:
            print(f"  {sign} {t.user} {t.relation} {t.object}")
    else:
        for (sign, rel), n in sorted(Counter((s, t.relation) for s, t in changes).items()):
            print(f"  {sign} {n} {rel}")
    print(f"{len(r.drift.missing)} to write, {len(r.drift.extra)} to delete; {verb} apply")


def run_reconcile(corpus: Path, api_url: str, store: str, *, dry_run: bool) -> int:
    org = Org.model_validate_json((corpus / "org.json").read_text())
    desired = tuples(org, load_acls(corpus))
    # The deployed server's preshared key, if it needs one: fetch it from SSM into the env,
    # never onto the command line, e.g.
    #   OPENFGA_API_TOKEN=$(aws ssm get-parameter --with-decryption ...) uv run authz reconcile
    with connect(api_url, os.environ.get("OPENFGA_API_TOKEN", "")) as client:
        r = reconcile(client, store, read_model(), desired, dry_run=dry_run)
    report(r, store)
    drifted = bool(r.drift.missing or r.drift.extra or r.new_model)
    return 1 if dry_run and drifted else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="authz")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("agree", help="check OpenFGA against the oracle on every pair")
    cmd.add_argument("--corpus", type=Path, default=Path("corpus"))
    cmd.add_argument("--api-url", default=API_URL)
    cmd = sub.add_parser("reconcile", help="bring a store to the current model and tuples")
    cmd.add_argument("--corpus", type=Path, default=Path("corpus"))
    cmd.add_argument("--api-url", default=API_URL)
    cmd.add_argument("--store", default=STORE_NAME)
    cmd.add_argument("--dry-run", action="store_true", help="report drift, change nothing")
    args = parser.parse_args(argv)
    if args.command == "reconcile":
        return run_reconcile(args.corpus, args.api_url, args.store, dry_run=args.dry_run)
    return agree(args.corpus, args.api_url)
