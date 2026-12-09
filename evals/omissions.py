"""Omissions by citation coverage: which facts a summary should state, and which of them no
claim cites. The expected facts are those of the subject, of the kinds the question asks
about (KINDS), in documents the requester may read; corpus/labels.json says which facts each
document states (`fact_ids_used`). A fact counts as covered when a claim cites a document
that states it.

Citing a document covers every fact in it, stated or not, so the rate this gives is a lower
bound on the true omission rate."""

import json
from typing import TYPE_CHECKING, NamedTuple

from api.app import DEFAULT_QUESTION
from hr_synth.build import load_acls
from hr_synth.models import FactKind, FactSet, Org
from hr_synth.oracle import allowed

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from pathlib import Path

# The fact kinds each question asks about (scripts/eval_generate.py asks these questions).
KINDS: dict[str, frozenset[FactKind]] = {
    DEFAULT_QUESTION: frozenset({"strength", "concern"}),
    "What concerns have been raised about this person?": frozenset({"concern", "pip_note"}),
    "How are they doing against their goals?": frozenset({"goal"}),
    "What did colleagues say about this person in their peer feedback?": frozenset({"peer_theme"}),
    "What should I know before their next 1:1?": frozenset({"action_item", "concern"}),
}


class Coverage(NamedTuple):
    expected: set[str]  # fact ids the summary should state
    covered: set[str]  # of those, the ones stated by a cited document
    shown: set[str]  # of those, the ones stated by a retrieved document: what the model saw

    @property
    def missed(self) -> set[str]:
        """End to end: retrieval and the model together."""
        return self.expected - self.covered

    @property
    def missed_in_retrieved(self) -> set[str]:
        """Generation only: facts the model was shown and did not cite."""
        return self.shown - self.covered


class Omissions:
    def __init__(self, corpus: Path) -> None:
        self._org = Org.model_validate_json((corpus / "org.json").read_text())
        self._acls = load_acls(corpus)
        facts = FactSet.model_validate_json((corpus / "facts.json").read_text()).facts
        self._kind = {f.fact_id: f.kind for f in facts}
        labels = json.loads((corpus / "labels.json").read_text())
        self._states: dict[str, list[str]] = {x["doc_id"]: x["fact_ids_used"] for x in labels}

    def measure(
        self,
        requester: str,
        subject: str,
        question: str | None,
        *,
        cited: Collection[str],
        retrieved: Collection[str],
    ) -> Coverage:
        kinds = KINDS[question or DEFAULT_QUESTION]
        user = self._org.by_id()[requester]
        expected = {
            fact
            for doc, acl in self._acls.items()
            if acl.subject_employee_id == subject and allowed(self._org, user, acl)
            for fact in self._states[doc]
            if self._kind[fact] in kinds
        }
        covered = {fact for doc in cited for fact in self._states[doc]} & expected
        shown = {fact for doc in retrieved for fact in self._states[doc]} & expected
        return Coverage(expected=expected, covered=covered, shown=shown)

    def run(self, run: Path) -> list[Coverage]:
        """One Coverage per output of a recorded run (scripts/eval_generate.py)."""
        outputs = [json.loads(line) for line in (run / "outputs.jsonl").read_text().splitlines()]
        return [
            self.measure(
                r["requester"],
                r["subject"],
                r["question"],
                cited={d for claim in r["summary"] for d in claim["doc_ids"]},
                retrieved={c["doc_id"] for c in r["citations"]},
            )
            for r in outputs
        ]


def rate(coverages: Iterable[Coverage], *, retrieved_only: bool = False) -> float:
    """Missed facts over expected facts, summed over outputs. With `retrieved_only`, only
    the facts the model was shown: generation alone."""
    missed = expected = 0
    for c in coverages:
        missed += len(c.missed_in_retrieved if retrieved_only else c.missed)
        expected += len(c.shown if retrieved_only else c.expected)
    return missed / expected
