from collections import Counter

from authz.testing import SMALL_ORG, every_visibility
from authz.tuples import ABOUT, Tuple, tuples


def test_every_document_gets_one_author_and_one_about_tuple() -> None:
    acls = every_visibility(SMALL_ORG)
    ts = tuples(SMALL_ORG, acls)
    for acl in acls.values():
        on_doc = [t for t in ts if t.object == f"document:{acl.doc_id}"]
        assert sorted(t.relation for t in on_doc) == sorted(["author", ABOUT[acl.visibility]])
        assert (
            Tuple(f"employee:{acl.subject_employee_id}", ABOUT[acl.visibility], on_doc[0].object)
            in ts
        )


def test_org_tuples_follow_the_employee_records() -> None:
    ts = tuples(SMALL_ORG, {})
    by_relation = Counter(t.relation for t in ts)
    people = len(SMALL_ORG.employees)
    assert by_relation["manager"] == sum(e.reports_to is not None for e in SMALL_ORG.employees)
    assert by_relation["hr_partner"] == sum(
        e.hr_partner_id is not None for e in SMALL_ORG.employees
    )
    # Peer groups need both directions: employee -> group (tupleset) and group -> member.
    assert by_relation["peer_group"] == by_relation["member"] == by_relation["itself"] == people
    assert Tuple("employee:i1", "itself", "employee:i1") in ts
    assert Tuple("employee:m1", "manager", "employee:i1") in ts
    assert Tuple("employee:d1", "manager", "employee:m1") in ts
    assert Tuple("employee:i1", "member", "peer_group:team-t1") in ts
