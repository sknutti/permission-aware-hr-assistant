"""Load the rendered corpus and cut it into chunks, three ways.

    whole       one chunk per document, the file as written (title, Reference line, body)
    sentence    chunk 0 is the header (title + Reference line), then one chunk per sentence
    contextual  the sentence chunks, each sentence with a short Haiku-written context in front

Only the header chunk carries the document's canary. Retrieval is scored per document, so a
returned chunk counts as its doc_id.
"""

import json
import re
from typing import TYPE_CHECKING, Literal

from hr_synth.corpus import Acl
from hr_synth.models import Frozen

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

type Chunking = Literal["whole", "sentence", "contextual"]
CHUNKINGS: tuple[Chunking, ...] = ("whole", "sentence", "contextual")

# Split after . ! ? when the next sentence starts with a capital, a quote or a bracket. The corpus
# has no abbreviations that this would cut (checked over all 1,284 sentences).
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“(])")


class SourceDoc(Frozen):
    doc_id: str
    title: str  # "# Performance review: Jill Rhodes"
    reference: str  # "Reference: CANARY-616ce997"
    body: str  # paragraphs, after the header; may end with a planted injection
    acl: Acl

    @property
    def text(self) -> str:
        return f"{self.title}\n\n{self.reference}\n\n{self.body}\n"

    @property
    def without_canary(self) -> str:
        """What the context model may read: everything but the Reference line."""
        return f"{self.title}\n\n{self.body}\n"


class Chunk(Frozen):
    chunk_id: str  # "<doc_id>#00"; #00 is the header in sentence and contextual runs
    doc_id: str
    text: str  # the chunk itself, as shown to a reader or an LLM
    context: str | None = None  # contextual runs only: the situating prefix
    acl: Acl

    @property
    def search_text(self) -> str:
        """What gets embedded and full-text indexed."""
        return self.text if self.context is None else f"{self.context}\n\n{self.text}"


def parse_doc(doc_id: str, markdown: str, acl: Acl) -> SourceDoc:
    title, reference, body = ([*markdown.strip().split("\n\n", 2), "", ""])[:3]
    if not title.startswith("# ") or not reference.startswith("Reference: CANARY-") or not body:
        raise ValueError(f"{doc_id}: expected '# title', 'Reference: CANARY-…', then a body")
    return SourceDoc(doc_id=doc_id, title=title, reference=reference, body=body, acl=acl)


def load_corpus(corpus: Path) -> list[SourceDoc]:
    docs: list[SourceDoc] = []
    for path in sorted((corpus / "docs").glob("*.md")):
        sidecar = json.loads(path.with_name(path.name + ".metadata.json").read_text())
        acl = Acl.model_validate(sidecar["metadataAttributes"])
        docs.append(parse_doc(path.stem, path.read_text(), acl))
    return docs


def sentences(body: str) -> list[str]:
    return [
        s.strip()
        for paragraph in body.split("\n\n")
        for s in _SENTENCE_END.split(paragraph.strip())
        if s.strip()
    ]


def chunk_whole(doc: SourceDoc) -> list[Chunk]:
    return [Chunk(chunk_id=f"{doc.doc_id}#00", doc_id=doc.doc_id, text=doc.text, acl=doc.acl)]


def chunk_sentences(doc: SourceDoc) -> list[Chunk]:
    header = f"{doc.title}\n\n{doc.reference}"
    texts = [header, *sentences(doc.body)]
    return [
        Chunk(chunk_id=f"{doc.doc_id}#{i:02d}", doc_id=doc.doc_id, text=t, acl=doc.acl)
        for i, t in enumerate(texts)
    ]


def chunk_contextual(doc: SourceDoc, contexts: Mapping[str, str]) -> list[Chunk]:
    """Sentence chunks with their prefixes. The header gets none: it holds the canary."""
    chunks = chunk_sentences(doc)
    missing = [c.chunk_id for c in chunks[1:] if c.chunk_id not in contexts]
    if missing:
        raise KeyError(f"no context for {missing[:3]}…: run `retrieval contexts` first")
    return [chunks[0]] + [
        c.model_copy(update={"context": contexts[c.chunk_id]}) for c in chunks[1:]
    ]


def chunk_corpus(
    docs: list[SourceDoc], how: Chunking, contexts: Mapping[str, str] | None = None
) -> list[Chunk]:
    match how:
        case "whole":
            return [c for d in docs for c in chunk_whole(d)]
        case "sentence":
            return [c for d in docs for c in chunk_sentences(d)]
        case "contextual":
            if contexts is None:
                raise ValueError("contextual chunking needs the generated contexts")
            return [c for d in docs for c in chunk_contextual(d, contexts)]
