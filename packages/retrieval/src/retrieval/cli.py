"""`retrieval` command line. Subcommands are added as the lab grows: gold, then index and eval."""

import argparse
from pathlib import Path

import lancedb

from hr_synth.corpus import plan_corpus
from hr_synth.models import FactSet, Org
from retrieval.chunking import CHUNKINGS, load_corpus
from retrieval.contextual import generate_contexts
from retrieval.eval import CONFIGS, markdown_table, run_eval, to_json
from retrieval.gold import GoldSet, build_gold_set
from retrieval.index import build_index
from retrieval.rerank import Reranker


def write_gold(corpus: Path) -> Path:
    """Build the gold set from the committed org and facts; write it beside them."""
    org = Org.model_validate_json((corpus / "org.json").read_text())
    facts = FactSet.model_validate_json((corpus / "facts.json").read_text())
    gold = build_gold_set(org, facts, plan_corpus(org, facts, org.seed), org.seed)
    path = corpus / "gold.json"
    path.write_text(gold.model_dump_json(indent=2) + "\n")
    return path


def evaluate(corpus: Path, db_path: Path, out: Path, *, rerank: bool, rerank_all: bool) -> int:
    org = Org.model_validate_json((corpus / "org.json").read_text())
    gold = GoldSet.model_validate_json((corpus / "gold.json").read_text())
    acls = {d.doc_id: d.acl for d in load_corpus(corpus)}
    configs = [c for c in CONFIGS if rerank or not c.rerank]
    reranker = Reranker(db_path / "rerank_cache.json") if rerank else None
    db = lancedb.connect(db_path)
    try:
        scores = run_eval(
            db, configs, gold.queries, org, acls, reranker, rerank_all_queries=rerank_all
        )
    finally:
        if reranker is not None:
            reranker.save()  # keep what was paid for, even if a later call failed
    out.mkdir(parents=True, exist_ok=True)
    table = markdown_table(scores)
    (out / "retrieval-eval.md").write_text(table + "\n")
    (out / "retrieval-eval.json").write_text(to_json(scores))
    print(table)
    if reranker is not None:
        print(f"\nrerank calls billed this run: {reranker.calls}")
    return 0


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
    ev = sub.add_parser("eval", help="score the LanceDB twin against the gold set")
    ev.add_argument("--corpus", type=Path, default=Path("corpus"))
    ev.add_argument("--db", type=Path, default=Path(".lancedb"))
    ev.add_argument("--out", type=Path, default=Path("results"))
    ev.add_argument("--no-rerank", action="store_true", help="skip the 12 reranked runs (free)")
    ev.add_argument(
        "--rerank-queries",
        choices=("scorable", "all"),
        default="scorable",
        help="reranked runs cover the queries with relevant docs (48) or all 78",
    )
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
    elif args.command == "eval":
        return evaluate(
            args.corpus,
            args.db,
            args.out,
            rerank=not args.no_rerank,
            rerank_all=args.rerank_queries == "all",
        )
    elif args.command == "index":
        for how, count in build_index(
            args.corpus, args.db, args.chunking or list(CHUNKINGS)
        ).items():
            print(f"chunks_{how}: {count} rows")
    return 0
