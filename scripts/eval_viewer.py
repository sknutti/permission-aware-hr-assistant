"""Build the open-coding viewer for one run of scripts/eval_generate.py: a single HTML file with
each output, its sources and a place for your notes.

    uv run python scripts/eval_viewer.py evals/runs/2026-12-08
    open evals/runs/2026-12-08/viewer.html

Notes save in the browser as you type. Export writes notes.json; put it in the run directory
and commit it. A rebuild embeds that notes.json, so the notes come back in a fresh browser.
All text renders as text, never as HTML: some documents carry planted prompt injections.
"""

import json
import sys
from pathlib import Path

from hr_synth.models import Org

CORPUS = Path("corpus")
run = Path(sys.argv[1])
rows = [json.loads(line) for line in (run / "outputs.jsonl").read_text().splitlines()]
org = Org.model_validate_json((CORPUS / "org.json").read_text())
people = {e.id: {"name": e.name, "title": e.title} for e in org.employees}

doc_ids = {c["doc_id"] for r in rows for c in r.get("citations", [])}
doc_ids |= {d for r in rows for d in r.get("flagged", [])}
docs = {}
for d in sorted(doc_ids):
    meta = json.loads((CORPUS / "docs" / f"{d}.md.metadata.json").read_text())
    docs[d] = {
        "text": (CORPUS / "docs" / f"{d}.md").read_text(),
        "visibility": meta["metadataAttributes"]["visibility"],
    }
notes_file = run / "notes.json"
notes = json.loads(notes_file.read_text()) if notes_file.exists() else {}

data = {"run": run.name, "rows": rows, "people": people, "docs": docs, "notes": notes}
template = (Path(__file__).parent / "eval_viewer.html").read_text()
# </ inside the JSON could end the script element early; \u003c keeps it inert.
payload = json.dumps(data).replace("</", "\\u003c/")
(run / "viewer.html").write_text(template.replace("/*DATA*/null", payload))
print(f"{run / 'viewer.html'}: {len(rows)} outputs, {len(docs)} documents, {len(notes)} notes")
