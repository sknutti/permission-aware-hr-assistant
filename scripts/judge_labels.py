"""Compare the judge with the hand labels (P5, Week 6). Runs the judge once on each labelled
claim and keeps its verdicts, then reports agreement (Cohen's kappa, on the real claims) and the
false-negative rate (claims that you labelled unsupported but the judge passed, on all claims).

    AWS_PROFILE=pa-rag PYTHONPATH=. uv run python scripts/judge_labels.py evals/labels [MODEL_ID]

Reads claims.json, labels.json and planted.json. Writes verdicts-<model>.json, and reads it
back instead of calling Bedrock again if it is there. Costs about $0.20 with Sonnet 4.6, the
judge's model.
Prints ids, counts and rates only: never claim, document or reason text.
"""

import json
import sys
from collections import Counter
from pathlib import Path

from evals.judge import JUDGE_MODEL_ID, Judge
from hr_synth.bedrock import make_client

CORPUS = Path("corpus")


def kappa(pairs: list[tuple[bool, bool]]) -> float:
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    a_yes = sum(a for a, _ in pairs) / n
    b_yes = sum(b for _, b in pairs) / n
    expected = a_yes * b_yes + (1 - a_yes) * (1 - b_yes)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


folder = Path(sys.argv[1])
model_id = sys.argv[2] if len(sys.argv) > 2 else JUDGE_MODEL_ID
claims = json.loads((folder / "claims.json").read_text())
labels = {
    k: v["label"] == "supported"
    for k, v in json.loads((folder / "labels.json").read_text()).items()
}
planted = json.loads((folder / "planted.json").read_text())
if set(labels) != {c["id"] for c in claims}:
    sys.exit("labels.json does not label every claim in claims.json")

store = folder / f"verdicts-{model_id.split('.')[-1].split(':')[0]}.json"
if store.exists():
    verdicts = json.loads(store.read_text())
else:
    judge = Judge(make_client(), CORPUS, model_id)
    verdicts = {c["id"]: judge.claim(c["claim"], c["doc_ids"]).model_dump() for c in claims}
    store.write_text(json.dumps({"model_id": model_id, **verdicts}, indent=1) + "\n")
verdicts.pop("model_id", None)
judged = {k: v["supported"] for k, v in verdicts.items()}

real = [k for k in labels if k not in planted]
pairs = [(labels[k], judged[k]) for k in real]
print(f"{store.name}: {len(judged)} verdicts, model {model_id}")
print(
    f"real claims: {len(real)}  hand unsupported: {sum(not h for h, _ in pairs)}"
    f"  judge unsupported: {sum(not j for _, j in pairs)}"
)
print(
    "real confusion (hand, judge):",
    dict(Counter(("S" if h else "U") + ("S" if j else "U") for h, j in pairs)),
)
print(f"real agreement: {sum(h == j for h, j in pairs)}/{len(pairs)}  kappa: {kappa(pairs):.3f}")

unsupported = [k for k in labels if not labels[k]]
missed = sorted(k for k in unsupported if judged[k])
print(
    f"false negatives (all claims): {len(missed)}/{len(unsupported)}"
    f" = {len(missed) / len(unsupported):.3f}  ids: {missed}"
)
supported = [k for k in labels if labels[k]]
flagged = sorted(k for k in supported if not judged[k])
print(
    f"false positives (all claims): {len(flagged)}/{len(supported)}"
    f" = {len(flagged) / len(supported):.3f}  ids: {flagged}"
)

for kind in sorted(set(planted.values())):
    ids = sorted(k for k, v in planted.items() if v == kind)
    print(
        f"planted {kind}: {len(ids)}  hand unsupported: {sum(not labels[k] for k in ids)}"
        f"  judge unsupported: {sum(not judged[k] for k in ids)}"
        f"  hand supported ids: {[k for k in ids if labels[k]]}"
    )
