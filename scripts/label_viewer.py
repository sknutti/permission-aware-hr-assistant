"""Build the labelling page for the judge's hand labels: each claim of evals/labels/claims.json
beside the full text (title and body) of the documents it cites, the same evidence the judge
(evals/judge.py) reads. Label each claim supported or not supported.

    uv run python scripts/label_viewer.py evals/labels [VERDICTS]
    open evals/labels/viewer.html

With VERDICTS (a verdicts-*.json from scripts/judge_labels.py) the page shows only the claims
where the judge and labels.json disagree, with the judge's verdict and reason and, for a planted
claim, the planted change. Use it after the labels are done, never before.

Labels save in the browser as you click. Export writes labels.json; put it in evals/labels and
commit it. A rebuild embeds that labels.json, and the browser then starts from it.
All text renders as text, never as HTML: some documents carry planted prompt injections.
"""

import hashlib
import json
import sys
from pathlib import Path

from hr_synth.models import Org
from retrieval.chunking import load_corpus

CORPUS = Path("corpus")
folder = Path(sys.argv[1])
claims = json.loads((folder / "claims.json").read_text())
org = Org.model_validate_json((CORPUS / "org.json").read_text())
people = {e.id: e.name for e in org.employees}
cited = {d for c in claims for d in c["doc_ids"]}
docs = {
    d.doc_id: {"title": d.title, "body": d.body} for d in load_corpus(CORPUS) if d.doc_id in cited
}
labels_file = folder / "labels.json"
labels = json.loads(labels_file.read_text()) if labels_file.exists() else {}
review = None
if len(sys.argv) > 2:
    verdicts = json.loads(Path(sys.argv[2]).read_text())
    model_id = verdicts.pop("model_id")
    planted = json.loads((folder / "planted.json").read_text())
    review = {
        k: {**v, "model_id": model_id, "planted": planted.get(k)}
        for k, v in verdicts.items()
        if v["supported"] != (labels[k]["label"] == "supported")
    }
    claims = [c for c in claims if c["id"] in review]

data = {
    "claims": claims,
    "people": people,
    "docs": docs,
    "labels": labels,
    "review": review,
    "labels_rev": hashlib.sha256(json.dumps(labels, sort_keys=True).encode()).hexdigest()[:12],
}
template = (Path(__file__).parent / "label_viewer.html").read_text()
# </ inside the JSON could end the script element early; \u003c keeps it inert.
payload = json.dumps(data).replace("</", "\\u003c/")
(folder / "viewer.html").write_text(template.replace("/*DATA*/null", payload))
print(
    f"{folder / 'viewer.html'}: {len(claims)} claims, {len(docs)} documents, {len(labels)} labels,"
    f" review: {review is not None}"
)
