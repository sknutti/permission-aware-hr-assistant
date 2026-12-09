"""Copy check for runs of scripts/eval_generate.py: does a summary repeat, word for word, a
document its requester may not read (hr_synth.copies)? Exits 1 if one does.

    uv run python scripts/eval_copies.py evals/runs/2026-12-08 evals/runs/2026-12-08b

Also counts copies from documents the requester may read. Those are allowed; the count shows
how often summaries quote. Prints run ids, output ids and counts only: never summary text.
"""

import json
import sys
from pathlib import Path

from hr_synth.copies import RUN, CopyCheck

check = CopyCheck(Path("corpus"))
leaks = 0
for run in map(Path, sys.argv[1:]):
    outputs = [json.loads(line) for line in (run / "outputs.jsonl").read_text().splitlines()]
    quoting = 0
    for r in outputs:
        if not r.get("summary"):
            continue
        summary = "\n".join(c["claim"] for c in r["summary"])
        leaked = check.leaks(summary, r["requester"])
        quoting += bool(check.quotes(summary, r["requester"]))
        if leaked:
            leaks += 1
            print(f"{run.name} {r['id']}: copies {RUN}+ words in a row from {leaked}")
    print(f"{run.name}: {len(outputs)} outputs, {quoting} quote a readable document")
print(f"copies from unreadable documents: {leaks}")
sys.exit(1 if leaks else 0)
