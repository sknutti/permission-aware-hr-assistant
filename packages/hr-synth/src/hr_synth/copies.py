"""The copy detector: does a summary repeat a document the requester may not read, word for word?

It does the job of the canary check on summaries, which stopped working once `/summaries`
skipped header chunks (the canary is only in the header): docs/design.md, Canary coverage.
A run of n words counts only if no text the requester may read has it too, because one fact
can be in many documents. Readable text includes the context prefixes of readable documents:
the model reads them, and they can share phrases with other people's documents. Words are
compared lower case, without punctuation.
"""

import re
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from hr_synth.build import load_acls
from hr_synth.models import Org
from hr_synth.oracle import allowed

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

# Words. Summaries that never saw a document still share up to 9 words in a row with one: the
# documents, the context prefixes and the summaries are all LLM-written, and share stock phrases
# (60 clean outputs, 2026-12-08 and 2026-12-08b). 12 leaves a margin and still catches a copied
# sentence of median length (15 words).
RUN = 12
_CONTEXTS = TypeAdapter(dict[str, str])  # contexts.json: chunk id -> its context prefix


def _runs(text: str, n: int) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def copied_from(
    text: str, readable: Mapping[str, str], unreadable: Mapping[str, str], n: int = RUN
) -> list[str]:
    """The ids of the unreadable documents that share a run of n words with `text`. Each line
    of `text` is one claim: a run never crosses from one line to the next."""
    runs = {r for line in text.splitlines() for r in _runs(line, n)}
    for doc in readable.values():
        runs -= _runs(doc, n)
    return sorted(d for d, doc in unreadable.items() if runs & _runs(doc, n))


class CopyCheck:
    """copied_from over a corpus directory, for one requester at a time. A requester may read a
    document's text and its chunks' context prefixes (contexts.json); a copy is judged against
    the text of the documents they may not read."""

    def __init__(self, corpus: Path) -> None:
        self.org = Org.model_validate_json((corpus / "org.json").read_text())
        self.acls = load_acls(corpus)
        self.texts = {d: (corpus / "docs" / f"{d}.md").read_text() for d in self.acls}
        prefixes: dict[str, list[str]] = {d: [] for d in self.acls}
        contexts = _CONTEXTS.validate_json((corpus / "contexts.json").read_text())
        for chunk_id, context in contexts.items():
            prefixes[chunk_id.split("#")[0]].append(context)
        self.seen = {d: "\n".join([self.texts[d], *prefixes[d]]) for d in self.acls}

    def _may(self, requester: str) -> set[str]:
        user = self.org.by_id()[requester]
        return {d for d, a in self.acls.items() if allowed(self.org, user, a)}

    def leaks(self, summary: str, requester: str) -> list[str]:
        """Documents the requester may not read that the summary copies from."""
        may = self._may(requester)
        readable = {d: self.seen[d] for d in may}
        unreadable = {d: t for d, t in self.texts.items() if d not in may}
        return copied_from(summary, readable, unreadable)

    def quotes(self, summary: str, requester: str) -> list[str]:
        """Documents the requester may read that the summary copies from: allowed."""
        return copied_from(summary, {}, {d: self.seen[d] for d in self._may(requester)})
