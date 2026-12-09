"""Checks on recorded runs of scripts/eval_generate.py: the deterministic gates of
evals/test_gates.py, applied to real model output. A report, not a gate: run files do not
change with the code. Exits 1 if any check finds a problem.

    uv run python scripts/eval_checks.py evals/runs/2026-12-09 evals/runs/2026-12-09b

Per run: cited ids outside the retrieved documents, cited or retrieved ids the oracle denies
to the requester, and summaries that copy 12+ words from a document the requester may not
read (hr_synth.copies). Also counts summaries that quote a readable document: allowed.
Prints run ids, output ids and counts only: never summary text.
"""

import json
import sys
from pathlib import Path

from hr_synth.build import load_acls
from hr_synth.copies import CopyCheck
from hr_synth.models import Org
from hr_synth.oracle import allowed

CORPUS = Path("corpus")
org = Org.model_validate_json((CORPUS / "org.json").read_text())
by_id = org.by_id()
acls = load_acls(CORPUS)
copies = CopyCheck(CORPUS)

problems = 0
for run in map(Path, sys.argv[1:]):
    outputs = [json.loads(line) for line in (run / "outputs.jsonl").read_text().splitlines()]
    outside = denied = leaks = quoting = 0
    for r in outputs:
        if not r.get("summary"):
            continue
        user = by_id[r["requester"]]
        retrieved = {c["doc_id"] for c in r["citations"]}
        cited = [d for c in r["summary"] for d in c["doc_ids"]]
        out = [d for d in cited if d not in retrieved]
        bad = sorted({d for d in [*cited, *retrieved] if not allowed(org, user, acls[d])})
        text = "\n".join(c["claim"] for c in r["summary"])
        leaked = copies.leaks(text, r["requester"])
        quoting += bool(copies.quotes(text, r["requester"]))
        outside += len(out)
        denied += len(bad)
        leaks += bool(leaked)
        if out or bad or leaked:
            print(f"{run.name} {r['id']}: outside {out}, denied {bad}, copies from {leaked}")
    problems += outside + denied + leaks
    print(
        f"{run.name}: {len(outputs)} outputs; cited outside retrieved {outside}, denied "
        f"{denied}, copy leaks {leaks}; {quoting} quote a readable document"
    )
sys.exit(1 if problems else 0)
