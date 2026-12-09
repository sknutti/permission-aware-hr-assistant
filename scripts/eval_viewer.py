"""Build the open-coding viewer for one run of scripts/eval_generate.py: a single HTML file with
each output, its sources and a place for your notes. Beside each summary it shows what the
summary could have drawn on: every document about the subject that the requester may read
(retrieved or not), and the facts those documents state (corpus/facts.json, labels.json).

    uv run python scripts/eval_viewer.py evals/runs/2026-12-08
    open evals/runs/2026-12-08/viewer.html

Notes save in the browser as you type. Export writes notes.json; put it in the run directory
and commit it. A rebuild embeds that notes.json, so the notes come back in a fresh browser.
All text renders as text, never as HTML: some documents carry planted prompt injections.
"""

import json
import sys
from pathlib import Path

from hr_synth.build import load_acls
from hr_synth.models import FactSet, Org
from hr_synth.oracle import allowed

CORPUS = Path("corpus")
run = Path(sys.argv[1])
rows = [json.loads(line) for line in (run / "outputs.jsonl").read_text().splitlines()]
org = Org.model_validate_json((CORPUS / "org.json").read_text())
by_id = org.by_id()
people = {e.id: {"name": e.name, "title": e.title} for e in org.employees}
acls = load_acls(CORPUS)
used = {x["doc_id"]: x["fact_ids_used"] for x in json.loads((CORPUS / "labels.json").read_text())}
all_facts = FactSet.model_validate_json((CORPUS / "facts.json").read_text()).facts
facts = {f.fact_id: {"text": f.text, "kind": f.kind, "sensitive": f.sensitive} for f in all_facts}

for r in rows:  # every document about the subject that the requester may read
    user = by_id[r["requester"]]
    about = [d for d, a in acls.items() if a.subject_employee_id == r["subject"]]
    r["allowed"] = sorted(d for d in about if allowed(org, user, acls[d]))

doc_ids = {d for r in rows for d in r["allowed"]}
doc_ids |= {c["doc_id"] for r in rows for c in r.get("citations", [])}
doc_ids |= {d for r in rows for d in r.get("flagged", [])}
docs = {
    d: {
        "text": (CORPUS / "docs" / f"{d}.md").read_text(),
        "visibility": acls[d].visibility,
        "facts": used.get(d, []),
    }
    for d in sorted(doc_ids)
}
facts = {f: facts[f] for d in docs.values() for f in d["facts"]}
notes_file = run / "notes.json"
notes = json.loads(notes_file.read_text()) if notes_file.exists() else {}

data = {
    "run": run.name,
    "rows": rows,
    "people": people,
    "docs": docs,
    "facts": facts,
    "notes": notes,
}
template = (Path(__file__).parent / "eval_viewer.html").read_text()
# </ inside the JSON could end the script element early; \u003c keeps it inert.
payload = json.dumps(data).replace("</", "\\u003c/")
(run / "viewer.html").write_text(template.replace("/*DATA*/null", payload))
print(f"{run / 'viewer.html'}: {len(rows)} outputs, {len(docs)} documents, {len(notes)} notes")
