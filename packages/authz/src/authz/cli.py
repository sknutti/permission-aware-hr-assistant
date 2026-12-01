"""`authz agree`: load the corpus into a fresh OpenFGA store, check every employee x document
pair against the oracle, print each disagreement. Exits 1 if there is any."""

import argparse
from pathlib import Path

from authz.agreement import agreement
from authz.fga import API_URL, connect, load, read_model
from authz.tuples import tuples
from hr_synth.build import load_acls
from hr_synth.models import Org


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="authz")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("agree", help="check OpenFGA against the oracle on every pair")
    cmd.add_argument("--corpus", type=Path, default=Path("corpus"))
    cmd.add_argument("--api-url", default=API_URL)
    args = parser.parse_args(argv)
    return agree(args.corpus, args.api_url)
