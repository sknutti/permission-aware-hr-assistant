from pathlib import Path

import lancedb
import pyarrow as pa
import pytest

from hr_synth.corpus import Acl
from hr_synth.models import Org
from hr_synth.oracle import allowed
from retrieval.chunking import load_corpus
from retrieval.filters import access_scope, exact_allows, exact_sql, subject_sql
from retrieval.gold import GoldSet
from retrieval.index import ACL_FIELDS
from retrieval.lance import create_table, scan

CORPUS = Path(__file__).resolve().parents[3] / "corpus"

type World = tuple[Org, list[Acl]]


@pytest.fixture(scope="module")
def world() -> World:
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    return org, [d.acl for d in load_corpus(CORPUS)]


def test_exact_filter_equals_the_oracle_on_every_pair(world: World) -> None:
    org, acls = world
    for user in org.employees:
        scope = access_scope(org, user.id)
        for acl in acls:
            assert exact_allows(scope, acl) == allowed(org, user, acl), (user.id, acl.doc_id)


def test_exact_sql_selects_what_the_oracle_allows(world: World, tmp_path: Path) -> None:
    """Run the SQL in LanceDB itself, so the test covers the filter the twin really applies."""
    org, acls = world
    rows = [{"doc_id": a.doc_id, **{f: getattr(a, f) for f in ACL_FIELDS}} for a in acls]
    table = create_table(lancedb.connect(tmp_path), "acls", pa.Table.from_pylist(rows))
    for user in org.employees:
        got = scan(table, exact_sql(access_scope(org, user.id)), len(acls)).to_arrow()
        expected = {a.doc_id for a in acls if allowed(org, user, a)}
        assert set(got.column("doc_id").to_pylist()) == expected, user.id


def test_exact_filter_fits_a_kb_or_all(world: World) -> None:
    """A KB filter combines at most 5 filters per orAll."""
    org, _ = world
    for user in org.employees:
        assert exact_sql(access_scope(org, user.id)).count(" OR ") + 1 <= 5


def test_subject_filter_is_coarser_than_the_oracle(world: World) -> None:
    """A manager's filter admits a report, and with them the report's HR-only note."""
    org, acls = world
    gold = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    q = next(q for q in gold.queries if q.kind == "pip_note" and q.caller_role == "manager")
    assert f"'{q.subject_id}'" in subject_sql(org, q.caller_id, acls)
    (hidden,) = q.hidden_doc_ids
    note = next(a for a in acls if a.doc_id == hidden)
    assert note.subject_employee_id == q.subject_id  # passes the subject filter
    assert not allowed(org, org.by_id()[q.caller_id], note)  # yet the oracle denies it
    assert not exact_allows(access_scope(org, q.caller_id), note)  # and the exact filter too
