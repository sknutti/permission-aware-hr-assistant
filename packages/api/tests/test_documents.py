"""GET /documents/{doc_id}: the source behind a citation, for whoever may view it.

SMALL_ORG in a real OpenFGA, as in test_summaries: m1 manages i1 and i2; i2 is i1's peer.
"""

import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from api.documents import CorpusDir
from authz.testing import SMALL_ORG
from hr_synth.oracle import allowed

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from api.testing import FakeDocuments
    from hr_synth.corpus import Acl

type Client = Callable[[str | None], TestClient]  # client(caller), from conftest


def _doc_about(acls: Mapping[str, Acl], subject: str, *, visible_to: str, hidden_from: str) -> str:
    """A document about the subject that one caller may view and another may not."""
    org = SMALL_ORG.by_id()
    return next(
        d
        for d, a in sorted(acls.items())
        if a.subject_employee_id == subject
        and allowed(SMALL_ORG, org[visible_to], a)
        and not allowed(SMALL_ORG, org[hidden_from], a)
    )


def test_a_manager_reads_a_document_about_a_direct_report(
    client: Client, acls: Mapping[str, Acl], docs: FakeDocuments
) -> None:
    doc = _doc_about(acls, "i1", visible_to="m1", hidden_from="i2")
    r = client("m1").get(f"/documents/{doc}")
    assert r.status_code == 200, r.text
    assert r.json() == {"doc_id": doc, "text": docs.texts[doc]}


def test_a_peer_gets_403_and_none_of_the_text(
    client: Client, acls: Mapping[str, Acl], docs: FakeDocuments
) -> None:
    doc = _doc_about(acls, "i1", visible_to="m1", hidden_from="i2")
    r = client("i2").get(f"/documents/{doc}")
    assert r.status_code == 403
    assert docs.texts[doc] not in r.text


def test_an_unknown_id_gets_the_same_403_and_never_touches_the_corpus(
    client: Client, docs: FakeDocuments
) -> None:
    r = client("m1").get("/documents/i1-review-404")
    assert r.status_code == 403
    assert docs.reads == []


def test_a_viewable_document_missing_from_the_corpus_is_a_404(
    client: Client, acls: Mapping[str, Acl], docs: FakeDocuments
) -> None:
    doc = _doc_about(acls, "i1", visible_to="m1", hidden_from="i2")
    del docs.texts[doc]
    assert client("m1").get(f"/documents/{doc}").status_code == 404


@pytest.mark.parametrize(
    "doc_id",
    [
        "org.json",  # a dot: no other file, no extension games
        "e003-goals-1.md",
        "E003-goals-1",  # ids are lower case
        "-e003",
        "e" * 65,
    ],
)
def test_a_malformed_id_gets_422_and_never_touches_the_corpus(
    client: Client, docs: FakeDocuments, doc_id: str
) -> None:
    assert client("m1").get(f"/documents/{doc_id}").status_code == 422
    assert docs.reads == []


@pytest.mark.parametrize("path", ["..", "..%2F..%2Forg.json", "%2E%2E%2Forg.json"])
def test_a_path_out_of_the_corpus_never_reaches_it(
    client: Client, docs: FakeDocuments, path: str
) -> None:
    """Normalized away by the client or the router (404), or refused by the pattern (422)."""
    r = client("m1").get(f"/documents/{path}")
    assert r.status_code in {404, 422}
    assert docs.reads == []


def test_each_request_logs_one_line_of_ids_and_the_decision_never_the_text(
    client: Client, acls: Mapping[str, Acl], docs: FakeDocuments, caplog: pytest.LogCaptureFixture
) -> None:
    doc = _doc_about(acls, "i1", visible_to="m1", hidden_from="i2")
    with caplog.at_level(logging.INFO, logger="api"):
        assert client("m1").get(f"/documents/{doc}").status_code == 200
        assert client("i2").get(f"/documents/{doc}").status_code == 403
    lines = [json.loads(rec.getMessage()) for rec in caplog.records if rec.name == "api"]
    assert lines == [
        {"request_id": "req-1", "caller": "m1", "doc_id": doc, "decision": "allow"},
        {"request_id": "req-1", "caller": "i2", "doc_id": doc, "decision": "deny"},
    ]
    assert all(docs.texts[doc] not in rec.getMessage() for rec in caplog.records)


def test_the_corpus_reads_a_document_by_id_and_nothing_outside_its_root(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "e003-goals-1.md").write_text("# Goals", encoding="utf-8")
    (tmp_path / "secret.md").write_text("outside", encoding="utf-8")
    corpus = CorpusDir(root)
    assert corpus.read("e003-goals-1") == "# Goals"
    assert corpus.read("e003-goals-2") is None
    assert corpus.read("../secret") is None  # the route's pattern stops this first; so does this
