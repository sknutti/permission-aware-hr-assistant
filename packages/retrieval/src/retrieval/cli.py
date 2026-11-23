"""`retrieval` command line. Subcommands are added as the lab grows: gold, then index and eval."""

import argparse
from pathlib import Path

from hr_synth.corpus import plan_corpus
from hr_synth.models import FactSet, Org
from retrieval.gold import build_gold_set


def write_gold(corpus: Path) -> Path:
    """Build the gold set from the committed org and facts; write it beside them."""
    org = Org.model_validate_json((corpus / "org.json").read_text())
    facts = FactSet.model_validate_json((corpus / "facts.json").read_text())
    gold = build_gold_set(org, facts, plan_corpus(org, facts, org.seed), org.seed)
    path = corpus / "gold.json"
    path.write_text(gold.model_dump_json(indent=2) + "\n")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="retrieval")
    sub = parser.add_subparsers(dest="command", required=True)
    gold = sub.add_parser("gold", help="write the gold query set to <corpus>/gold.json")
    gold.add_argument("--corpus", type=Path, default=Path("corpus"))
    args = parser.parse_args(argv)
    if args.command == "gold":
        print(f"wrote {write_gold(args.corpus)}")
    return 0
