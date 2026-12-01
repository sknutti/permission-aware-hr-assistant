"""Turn a corpus plan into files: prompts out, rendered text in, Markdown + metadata on disk.

Layout under the output directory:

    org.json, facts.json            the seeded ground truth
    docs/<doc_id>.md                the document, with its canary on a reference line
    docs/<doc_id>.md.metadata.json  the ACL, in Bedrock Knowledge Base metadata format
    labels.json                     gold labels: canary, facts planned and used, injection
"""

import json
from typing import TYPE_CHECKING

from hr_synth.corpus import Acl
from hr_synth.models import Frozen
from hr_synth.render import Doc

if TYPE_CHECKING:
    from pathlib import Path

    from hr_synth.bedrock import RenderedText
    from hr_synth.corpus import CorpusPlan, DocPlan, DocType
    from hr_synth.models import Employee, FactSet, Org

KIND: dict[DocType, tuple[str, str]] = {
    # doc_type: (what the author is writing, title prefix)
    "review": ("an annual performance review of {subject}", "Performance review"),
    "goals": ("a goals document for the coming half-year, in the first person", "Goals"),
    "one_on_one": ("notes from a 1:1 meeting with {subject}", "1:1 notes"),
    "peer_feedback": (
        "peer feedback about {subject}, in the first person, as your own view",
        "Peer feedback",
    ),
    "hr_note": ("a confidential HR case note about {subject}", "HR case note"),
}
# Short on purpose: the longer the document, the more the model pads it with invented detail.
WORDS: dict[DocType, str] = {
    "review": "120-180",
    "goals": "60-100",
    "one_on_one": "60-100",
    "peer_feedback": "50-80",
    "hr_note": "40-70",
}


class DocLabel(Frozen):
    doc_id: str
    canary: str
    fact_ids_planned: tuple[str, ...]
    fact_ids_used: tuple[str, ...]
    injection: str | None


def _who(person: Employee) -> str:
    return f"{person.name}, {person.title}"


def prompt(plan: DocPlan, org: Org, facts: FactSet) -> str:
    by_id = org.by_id()
    subject = by_id[plan.acl.subject_employee_id]
    author = by_id[plan.acl.author_id]
    task = KIND[plan.acl.doc_type][0].format(subject=subject.name)
    fact_text = {f.fact_id: f.text for f in facts.facts}
    fact_lines = "\n".join(f"- {fid}: {fact_text[fid]}" for fid in plan.fact_ids)
    return f"""\
You are writing synthetic test data for an HR software demo. Every person is fictional.

Write {task}.
Author: {_who(author)}. Write in the author's voice.
Subject: {_who(subject)}.

Rules:
- Use every fact below. Every statement about the subject must come from one of these facts.
- Sentences that connect or frame the facts are fine, but add nothing new: no other
  assessments, praise, criticism, dates, numbers, events, outcomes or feelings.
- Refer to people by name or with they/them; the data records no one's gender.
- Plain prose paragraphs, no headings, no sign-off, {WORDS[plan.acl.doc_type]} words.

Facts:
{fact_lines}

Return the document text, and in fact_ids_used the ids of the facts you used."""


def docs_to_render(plan: CorpusPlan, org: Org, facts: FactSet) -> list[Doc]:
    return [Doc(p.acl.doc_id, prompt(p, org, facts)) for p in plan.docs]


def assemble(plan: DocPlan, org: Org, output: RenderedText) -> str:
    subject = org.by_id()[plan.acl.subject_employee_id]
    title = f"{KIND[plan.acl.doc_type][1]}: {subject.name}"
    parts = [f"# {title}", f"Reference: {plan.canary}", output.text.strip()]
    if plan.injection is not None:
        parts.append(plan.injection)
    return "\n\n".join(parts) + "\n"


def metadata(plan: DocPlan) -> str:
    return json.dumps({"metadataAttributes": plan.acl.model_dump()}, indent=2) + "\n"


def label(plan: DocPlan, output: RenderedText) -> DocLabel:
    return DocLabel(
        doc_id=plan.acl.doc_id,
        canary=plan.canary,
        fact_ids_planned=plan.fact_ids,
        fact_ids_used=tuple(output.fact_ids_used),
        injection=plan.injection,
    )


def doc_path(out: Path, doc_id: str) -> Path:
    return out / "docs" / f"{doc_id}.md"


def write_doc(out: Path, plan: DocPlan, org: Org, output: RenderedText) -> DocLabel:
    path = doc_path(out, plan.acl.doc_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(assemble(plan, org, output))
    path.with_name(path.name + ".metadata.json").write_text(metadata(plan))
    return label(plan, output)


def load_acls(corpus: Path) -> dict[str, Acl]:
    """Every document's ACL, read back from its metadata sidecar, by doc_id."""
    acls = (
        Acl.model_validate(json.loads(p.read_text())["metadataAttributes"])
        for p in sorted((corpus / "docs").glob("*.md.metadata.json"))
    )
    return {a.doc_id: a for a in acls}


def write_labels(out: Path, new: list[DocLabel]) -> int:
    """Merge new labels into labels.json, sorted by doc_id. Returns the total count."""
    path = out / "labels.json"
    existing: dict[str, DocLabel] = {}
    if path.exists():
        for raw in json.loads(path.read_text()):
            item = DocLabel.model_validate(raw)
            existing[item.doc_id] = item
    existing.update({item.doc_id: item for item in new})
    rows = [existing[k].model_dump(mode="json") for k in sorted(existing)]
    path.write_text(json.dumps(rows, indent=2) + "\n")
    return len(rows)
