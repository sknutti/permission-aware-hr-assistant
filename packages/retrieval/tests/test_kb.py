import json
from pathlib import Path
from typing import Any

import pytest

from hr_synth.corpus import Acl
from hr_synth.models import Org
from hr_synth.oracle import allowed
from retrieval.chunking import chunk_contextual, load_corpus, parse_doc
from retrieval.filters import access_scope
from retrieval.gold import GoldSet
from retrieval.index import ACL_FIELDS
from retrieval.kb import METADATA_LIMIT, exact_filter, export_chunks, matches, sidecar
from retrieval.kb_probe import probe_exact, probe_operators

DOC = parse_doc(
    "e001-review-1",
    "# Performance review: Sam Lee\n\nReference: CANARY-0000abcd\n\n"
    "Sam writes clear design docs. They are calm during incidents.\n",
    Acl(
        doc_id="e001-review-1",
        subject_employee_id="e001",
        author_id="e009",
        doc_type="review",
        visibility="manager_chain",
        org_unit="platform",
    ),
)
CONTEXTS = {
    "e001-review-1#01": "From Sam Lee's review, on their writing.",
    "e001-review-1#02": "From Sam Lee's review, on incidents.",
}


def test_one_file_per_chunk_holding_what_the_twin_embedded(tmp_path: Path) -> None:
    out = tmp_path / "kb"
    chunks = chunk_contextual(DOC, CONTEXTS)
    assert export_chunks(chunks, out) == 3
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.txt"))
    assert files == ["e001-review-1/00.txt", "e001-review-1/01.txt", "e001-review-1/02.txt"]
    for c in chunks:
        path = out / c.doc_id / f"{c.chunk_id.split('#')[1]}.txt"
        assert path.read_text() == c.search_text
        meta = json.loads(path.with_name(path.name + ".metadata.json").read_text())
        assert meta == sidecar(c)


def test_sidecar_carries_the_acl_and_chunk_id_unembedded() -> None:
    (header, *_) = chunk_contextual(DOC, CONTEXTS)
    attrs = sidecar(header)["metadataAttributes"]
    # The simple form (plain strings): filterable, and not prepended to the embedded text.
    assert attrs == {
        "chunk_id": "e001-review-1#00",
        "doc_id": "e001-review-1",
        "subject_employee_id": "e001",
        "author_id": "e009",
        "doc_type": "review",
        "visibility": "manager_chain",
        "org_unit": "platform",
    }
    assert len(json.dumps(attrs).encode()) < METADATA_LIMIT


def test_export_replaces_a_previous_export_but_nothing_else(tmp_path: Path) -> None:
    out = tmp_path / "kb"
    chunks = chunk_contextual(DOC, CONTEXTS)
    export_chunks(chunks, out)
    (out / "gone-doc").mkdir()
    (out / "gone-doc" / "00.txt").write_text("old")
    export_chunks(chunks, out)
    assert not (out / "gone-doc").exists()

    other = tmp_path / "not-an-export"
    other.mkdir()
    with pytest.raises(FileExistsError):
        export_chunks(chunks, other)


# --- exact_filter and the probe ---------------------------------------------------------------

CORPUS = Path(__file__).resolve().parents[3] / "corpus"


@pytest.fixture(scope="module")
def world() -> tuple[Org, list[Acl]]:
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    return org, [d.acl for d in load_corpus(CORPUS)]


def _meta(acl: Acl) -> dict[str, str]:
    return {"chunk_id": f"{acl.doc_id}#00", "doc_id": acl.doc_id} | {
        f: getattr(acl, f) for f in ACL_FIELDS
    }


def test_exact_filter_selects_what_the_oracle_allows_on_every_pair(
    world: tuple[Org, list[Acl]],
) -> None:
    org, acls = world
    for user in org.employees:
        f = exact_filter(access_scope(org, user.id))
        for acl in acls:
            assert matches(f, _meta(acl)) == allowed(org, user, acl), (user.id, acl.doc_id)


def test_exact_filter_fits_the_kb_shape(world: tuple[Org, list[Acl]]) -> None:
    """At most 5 filters per orAll and andAll, and one level of nesting."""
    org, _ = world
    leaves = {"equals", "in"}
    for user in org.employees:
        f = exact_filter(access_scope(org, user.id))
        assert set(f) == {"orAll"}
        assert 2 <= len(f["orAll"]) <= 5
        for clause in f["orAll"]:
            ((op, arg),) = clause.items()
            assert op in leaves | {"andAll"}
            if op == "andAll":
                assert len(arg) == 2 and all(next(iter(g)) in leaves for g in arg)


class FakeKB:
    """Applies filters with kb.matches, except the operators in `ignores`, which it drops the way
    an unsupported operator may be dropped."""

    def __init__(self, rows: list[dict[str, str]], ignores: frozenset[str] = frozenset()) -> None:
        self.rows = rows
        self.ignores = ignores

    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        search = retrievalConfiguration["vectorSearchConfiguration"]
        f = search.get("filter")
        keep = [r for r in self.rows if f is None or next(iter(f)) in self.ignores or matches(f, r)]
        hits = keep[: search["numberOfResults"]]
        return {
            "retrievalResults": [
                {"score": 1.0, "metadata": {**r, "x-amz-bedrock-kb-chunk-id": "x"}} for r in hits
            ]
        }


def test_probe_flags_an_ignored_operator(world: tuple[Org, list[Acl]]) -> None:
    _, acls = world
    kb = FakeKB([_meta(a) for a in acls], ignores=frozenset({"startsWith"}))
    status = {r.case.split()[0]: r.status for r in probe_operators(kb, "kb")}
    assert status["startsWith"] == "ignored"
    assert {s for op, s in status.items() if op != "startsWith"} == {"applied"}


def test_probe_exact_passes_when_the_kb_applies_the_filter(
    world: tuple[Org, list[Acl]],
) -> None:
    org, acls = world
    gold = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    by_doc = {a.doc_id: a for a in acls}
    doc_ids = [a.doc_id for a in acls]  # one chunk per doc in the fake
    kb = FakeKB([_meta(a) for a in acls])
    results = probe_exact(kb, "kb", org, by_doc, gold.queries, doc_ids)
    assert len(results) == 6  # one per caller role
    assert all(r.status == "applied" and r.violations == 0 for r in results)
    assert all("denied" in r.note for r in results)

    leaky = FakeKB([_meta(a) for a in acls], ignores=frozenset({"orAll"}))
    leaked = probe_exact(leaky, "kb", org, by_doc, gold.queries, doc_ids)
    assert any(r.status == "ignored" for r in leaked)


def test_probe_exact_flags_a_filter_that_drops_visible_chunks(
    world: tuple[Org, list[Acl]],
) -> None:
    """A narrow caller sees fewer than 100 chunks: all of them must come back."""
    org, acls = world
    gold = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    by_doc = {a.doc_id: a for a in acls}
    shy = FakeKB([_meta(a) for a in acls if a.doc_type != "goals"])  # loses every goals doc
    results = probe_exact(shy, "kb", org, by_doc, gold.queries, [a.doc_id for a in acls])
    assert any(r.status == "incomplete" for r in results)
