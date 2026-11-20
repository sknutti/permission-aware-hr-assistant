"""hr-synth command line.

hr-synth generate --seed 42 --out data       org.json and facts.json only (free, reproducible)
hr-synth render --seed 42 --out corpus       plus ~300 documents rendered by Bedrock (costs money)
"""

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from hr_synth.build import doc_path, docs_to_render, write_doc, write_labels
from hr_synth.corpus import plan_corpus
from hr_synth.facts import generate_facts
from hr_synth.org import generate_org
from hr_synth.render import Failed, render

if TYPE_CHECKING:
    from hr_synth.bedrock import ConverseClient
    from hr_synth.build import DocLabel
    from hr_synth.corpus import CorpusPlan, DocPlan
    from hr_synth.models import FactSet, Org


def generate_files(seed: int, out: Path) -> tuple[Org, FactSet]:
    org = generate_org(seed)
    facts = generate_facts(org, seed)
    out.mkdir(parents=True, exist_ok=True)
    (out / "org.json").write_text(org.model_dump_json(indent=2) + "\n")
    (out / "facts.json").write_text(facts.model_dump_json(indent=2) + "\n")
    print(f"wrote {len(org.employees)} employees and {len(facts.facts)} facts to {out}")
    return org, facts


def sample_plan(plan: CorpusPlan) -> CorpusPlan:
    """The first document of each type: a cheap tracer bullet before the full render."""
    seen: set[str] = set()
    picked: list[DocPlan] = []
    for doc in plan.docs:
        if doc.acl.doc_type not in seen:
            seen.add(doc.acl.doc_type)
            picked.append(doc)
    return plan.model_copy(update={"docs": tuple(picked)})


def render_corpus(
    seed: int,
    out: Path,
    *,
    sample: bool,
    force: bool,
    client: ConverseClient | None = None,
) -> int:
    org, facts = generate_files(seed, out)
    plan = plan_corpus(org, facts, seed)
    if sample:
        plan = sample_plan(plan)
    todo = [p for p in plan.docs if force or not doc_path(out, p.acl.doc_id).exists()]
    print(f"rendering {len(todo)} of {len(plan.docs)} planned documents")
    by_id = {p.acl.doc_id: p for p in todo}
    outcomes = render(
        docs_to_render(plan.model_copy(update={"docs": tuple(todo)}), org, facts), client
    )

    labels: list[DocLabel] = []
    failed = 0
    for outcome in outcomes:
        if isinstance(outcome, Failed):
            failed += 1
            print(f"FAILED {outcome.doc_id} after {outcome.attempts} attempts: {outcome.reason}")
            continue
        labels.append(write_doc(out, by_id[outcome.doc_id], org, outcome.output))
    total = write_labels(out, labels)
    print(f"wrote {len(labels)} documents, {failed} failed; labels.json has {total} entries")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hr-synth")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="write org.json and facts.json from a seed")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", type=Path, default=Path("data"))
    ren = sub.add_parser("render", help="generate, then render the documents with Bedrock")
    ren.add_argument("--seed", type=int, default=42)
    ren.add_argument("--out", type=Path, default=Path("corpus"))
    ren.add_argument("--sample", action="store_true", help="one document of each type only")
    ren.add_argument("--force", action="store_true", help="re-render documents already on disk")
    args = parser.parse_args(argv)
    if args.command == "generate":
        generate_files(args.seed, args.out)
        return 0
    return render_corpus(args.seed, args.out, sample=args.sample, force=args.force)
