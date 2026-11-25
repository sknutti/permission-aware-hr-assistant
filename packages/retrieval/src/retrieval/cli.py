"""`retrieval` command line. Subcommands are added as the lab grows: gold, then index and eval."""

import argparse
from pathlib import Path

from hr_synth.corpus import plan_corpus
from hr_synth.models import FactSet, Org
from retrieval.chunking import CHUNKINGS, load_corpus
from retrieval.contextual import generate_contexts
from retrieval.gold import build_gold_set
from retrieval.index import build_index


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
    ctx = sub.add_parser(
        "contexts", help="generate contextual prefixes into <corpus>/contexts.json"
    )
    ctx.add_argument("--corpus", type=Path, default=Path("corpus"))
    ctx.add_argument("--doc", action="append", help="only this doc_id (repeatable)")
    idx = sub.add_parser("index", help="build the LanceDB tables (embeds with Titan v2)")
    idx.add_argument("--corpus", type=Path, default=Path("corpus"))
    idx.add_argument("--db", type=Path, default=Path(".lancedb"))
    idx.add_argument("--chunking", choices=CHUNKINGS, action="append")
    args = parser.parse_args(argv)
    if args.command == "gold":
        print(f"wrote {write_gold(args.corpus)}")
    elif args.command == "contexts":
        docs = load_corpus(args.corpus)
        if args.doc:
            docs = [d for d in docs if d.doc_id in set(args.doc)]
        made, failed = generate_contexts(docs, args.corpus / "contexts.json")
        print(f"generated {made} contexts, {len(failed)} failed")
        return 1 if failed else 0
    elif args.command == "index":
        for how, count in build_index(
            args.corpus, args.db, args.chunking or list(CHUNKINGS)
        ).items():
            print(f"chunks_{how}: {count} rows")
    return 0
