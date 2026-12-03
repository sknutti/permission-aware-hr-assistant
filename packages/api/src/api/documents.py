"""The source documents a citation points at: the rendered corpus, one Markdown file per doc_id.

The Lambda zip carries `corpus/docs` (scripts/package_lambda.sh); CORPUS_DIR says where.
Reading is not the authorization: the route checks OpenFGA's `viewer` first, and only then
reads, so an unknown or forbidden id never touches the disk.
"""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path


class Documents(Protocol):
    def read(self, doc_id: str) -> str | None:
        """The document's text, or None when there is no such document."""
        ...


class CorpusDir:
    """The corpus directory. An id that would resolve outside it reads as no document: the
    route's id pattern refuses such ids first, and this holds even if the pattern changes."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def read(self, doc_id: str) -> str | None:
        path = (self.root / f"{doc_id}.md").resolve()
        if path.parent != self.root or not path.is_file():
            return None
        return path.read_text(encoding="utf-8")
