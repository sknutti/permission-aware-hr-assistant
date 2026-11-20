"""The oracle on hand-written cases over a tiny hand-built org, then invariants on the real one."""

import pytest

from hr_synth.corpus import Acl, DocType, Visibility, plan_corpus
from hr_synth.facts import generate_facts
from hr_synth.models import Employee, Org, Role, Team
from hr_synth.oracle import allowed, manager_chain
from hr_synth.org import generate_org


def _emp(
    emp_id: str,
    role: Role,
    team_id: str | None,
    reports_to: str | None,
    hr: str | None,
    peer_group: str,
) -> Employee:
    return Employee(
        id=emp_id,
        name=emp_id.upper(),
        email=f"{emp_id}@example.com",
        title=role,
        role=role,
        team_id=team_id,
        reports_to=reports_to,
        hr_partner_id=hr,
        peer_group=peer_group,
    )


#  h1, h2: HR partners.  d1 (HR h1) and d2 (HR h2): directors.
#  d1 -> m1 (team t1: i1, i2) and m2 (team t2: i3).   d2 -> m3 (team t3: i4).
ORG = Org(
    seed=0,
    teams=(
        Team(id="t1", name="T1", manager_id="m1", director_id="d1"),
        Team(id="t2", name="T2", manager_id="m2", director_id="d1"),
        Team(id="t3", name="T3", manager_id="m3", director_id="d2"),
    ),
    employees=(
        _emp("h1", "hr_partner", None, None, None, "hr"),
        _emp("h2", "hr_partner", None, None, None, "hr"),
        _emp("d1", "director", None, None, "h1", "directors"),
        _emp("d2", "director", None, None, "h2", "directors"),
        _emp("m1", "manager", "t1", "d1", "h1", "managers-d1"),
        _emp("m2", "manager", "t2", "d1", "h1", "managers-d1"),
        _emp("m3", "manager", "t3", "d2", "h2", "managers-d2"),
        _emp("i1", "ic", "t1", "m1", "h1", "team-t1"),
        _emp("i2", "ic", "t1", "m1", "h1", "team-t1"),
        _emp("i3", "ic", "t2", "m2", "h1", "team-t2"),
        _emp("i4", "ic", "t3", "m3", "h2", "team-t3"),
    ),
)


def _doc(doc_type: DocType, author: str, visibility: Visibility) -> Acl:
    return Acl(
        doc_id=f"i1-{doc_type}",
        subject_employee_id="i1",
        author_id=author,
        doc_type=doc_type,
        visibility=visibility,
        org_unit="t1",
    )


REVIEW = _doc("review", "m1", "manager_chain")
GOALS = _doc("goals", "i1", "peer_shared")
PEER = _doc("peer_feedback", "i2", "manager_chain")
HR_NOTE = _doc("hr_note", "h1", "hr_only")
SELF = _doc("goals", "i1", "self")  # no generated doc is self-only yet; the rule still holds

# Every user against every document about i1. Readers listed; everyone else is denied.
READERS = {
    "review": (REVIEW, {"i1", "m1", "d1", "h1"}),
    "goals": (GOALS, {"i1", "i2", "m1", "d1", "h1"}),
    "peer-feedback": (PEER, {"i1", "i2", "m1", "d1", "h1"}),
    "hr-note": (HR_NOTE, {"h1"}),
    "self": (SELF, {"i1"}),
}
CASES = [
    pytest.param(doc, user.id, user.id in readers, id=f"{name}-{user.id}")
    for name, (doc, readers) in READERS.items()
    for user in ORG.employees
]


@pytest.mark.parametrize(("doc", "user_id", "expected"), CASES)
def test_allowed(doc: Acl, user_id: str, expected: bool) -> None:
    assert allowed(ORG, ORG.by_id()[user_id], doc) is expected


def test_manager_chain_is_nearest_first() -> None:
    assert manager_chain(ORG, "i1") == ["m1", "d1"]
    assert manager_chain(ORG, "d1") == []


def test_reporting_cycle_is_an_error() -> None:
    a = _emp("a", "manager", "t1", "b", "h1", "x")
    b = _emp("b", "manager", "t1", "a", "h1", "x")
    with pytest.raises(ValueError, match="cycle"):
        manager_chain(Org(seed=0, teams=(), employees=(a, b)), "a")


@pytest.fixture(scope="module")
def seeded() -> tuple[Org, list[Acl]]:
    org = generate_org(42)
    plan = plan_corpus(org, generate_facts(org, 42), 42)
    return org, [p.acl for p in plan.docs]


def test_author_always_reads_own_doc(seeded: tuple[Org, list[Acl]]) -> None:
    org, docs = seeded
    by_id = org.by_id()
    assert all(allowed(org, by_id[d.author_id], d) for d in docs)


def test_hr_notes_reach_only_their_hr_partner(seeded: tuple[Org, list[Acl]]) -> None:
    org, docs = seeded
    by_id = org.by_id()
    for doc in (d for d in docs if d.visibility == "hr_only"):
        readers = {e.id for e in org.employees if allowed(org, e, doc)}
        assert readers == {by_id[doc.subject_employee_id].hr_partner_id}
