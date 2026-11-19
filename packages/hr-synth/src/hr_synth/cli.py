"""hr-synth command line: `hr-synth generate --seed 42 --out data`."""

import argparse
from pathlib import Path

from hr_synth.facts import generate_facts
from hr_synth.org import generate_org


def _generate(seed: int, out: Path) -> None:
    org = generate_org(seed)
    facts = generate_facts(org, seed)
    out.mkdir(parents=True, exist_ok=True)
    (out / "org.json").write_text(org.model_dump_json(indent=2) + "\n")
    (out / "facts.json").write_text(facts.model_dump_json(indent=2) + "\n")
    print(f"wrote {len(org.employees)} employees and {len(facts.facts)} facts to {out}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="hr-synth")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="write org.json and facts.json from a seed")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    if args.command == "generate":
        _generate(args.seed, args.out)
