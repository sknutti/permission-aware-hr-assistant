"""Permission-aware retrieval: filter before, check after.

1. OpenFGA ListObjects: every document the caller may view.
2. KB Retrieve with `doc_id in [...]`, so the top results are ones the caller may see.
   S3 Vectors takes at most 100 filter constraints a query (each id is one, and so is the
   subject narrowing), so a longer list is split into groups, one Retrieve each, merged by
   score.
3. OpenFGA BatchCheck on every document returned, with the freshest read OpenFGA offers.
   This is the authorization. The pre-filter can fail open: the KB may misapply a filter,
   and access revoked after ListObjects ran is still in its list. Anything that fails the
   check is dropped and reported, never shown.

Filtering on doc_id, not on the ACL fields stored beside each chunk, means the index's own
copy of the ACLs (only as fresh as the last ingest) is never trusted.
"""

from typing import TYPE_CHECKING

from authz.fga import list_viewable, viewable
from hr_synth.models import Frozen
from retrieval.kb import Hit, and_all, equals, in_, retrieve

if TYPE_CHECKING:
    from collections.abc import Sequence

    from openfga_sdk.sync import OpenFgaClient

    from retrieval.kb import Filter, RetrieveClient

MAX_FILTER_VALUES = 100  # S3 Vectors: filter constraints per query on an ENHANCED index
HEADER = "#00"  # a document's first chunk: in sentence and contextual chunking, its header


class SecureResult(Frozen):
    hits: list[Hit]  # the top n chunks the caller may see, best first
    denied: list[Hit]  # returned by the KB but refused by the after-check
    visible_docs: int  # documents ListObjects allowed
    retrieve_calls: int


def doc_filters(doc_ids: Sequence[str], subject_id: str | None = None) -> list[Filter]:
    """`doc_id in [...]` filters of at most MAX_FILTER_VALUES constraints each, narrowed to
    documents about one employee when subject_id is given (which takes one constraint)."""
    size = MAX_FILTER_VALUES - (subject_id is not None)
    groups = [in_("doc_id", doc_ids[i : i + size]) for i in range(0, len(doc_ids), size)]
    if subject_id is None:
        return groups
    about = equals("subject_employee_id", subject_id)
    return [and_all(g, about) for g in groups]


def merge(groups: Sequence[Sequence[Hit]]) -> list[Hit]:
    """One list, best score first, each chunk once."""
    best: dict[str, Hit] = {}
    for h in (h for g in groups for h in g):
        if h.chunk_id not in best or h.score > best[h.chunk_id].score:
            best[h.chunk_id] = h
    return sorted(best.values(), key=lambda h: h.score, reverse=True)


def secure_retrieve(
    kb: RetrieveClient,
    kb_id: str,
    fga: OpenFgaClient,
    employee_id: str,
    query: str,
    n: int = 10,
    subject_id: str | None = None,
    *,
    skip_headers: bool = False,
) -> SecureResult:
    """subject_id narrows the search to documents about that employee. That is relevance,
    not authorization: the subject comes from the KB's metadata, so a hit about someone else
    is dropped here as well, and the after-check still decides what the caller may see.

    skip_headers drops each document's header chunk (#00: title and reference code) from the
    hits, after the after-check, so a denied header is still reported. It asks the KB for 2n,
    so the headers do not take slots from content. Only for sentence and contextual chunking:
    in whole-document chunking, #00 is the whole document."""
    visible = list_viewable(fga, employee_id)
    filters = doc_filters(visible, subject_id)
    fetch = 2 * n if skip_headers else n
    hits = merge([retrieve(kb, kb_id, query, filter=f, n=fetch) for f in filters])
    if subject_id is not None:
        hits = [h for h in hits if h.metadata.get("subject_employee_id") == subject_id]
    # Check every returned document, not just the top n: a denied chunk must not take a slot
    # from an allowed one, and every denial is reported.
    ok = viewable(fga, employee_id, {h.doc_id for h in hits})
    shown = [h for h in hits if h.doc_id in ok]
    if skip_headers:
        shown = [h for h in shown if not h.chunk_id.endswith(HEADER)]
    return SecureResult(
        hits=shown[:n],
        denied=[h for h in hits if h.doc_id not in ok],
        visible_docs=len(visible),
        retrieve_calls=len(filters),
    )
