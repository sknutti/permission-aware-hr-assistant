"""A small org and documents for tests. Imported by tests; never by production code."""

import copy
from typing import TYPE_CHECKING, Any, get_args

from hr_synth.corpus import Acl, Visibility
from hr_synth.models import Employee, Org, Role, Team

if TYPE_CHECKING:
    from collections.abc import Mapping


def _emp(emp_id: str, role: Role, reports_to: str | None, peer_group: str) -> Employee:
    return Employee(
        id=emp_id,
        name=emp_id.upper(),
        email=f"{emp_id}@example.com",
        title=role,
        role=role,
        team_id=None,
        reports_to=reports_to,
        hr_partner_id=None if role == "hr_partner" else "h1",
        peer_group=peer_group,
    )


# d1 directs m1 and m2; m1 manages i1 and i2, m2 manages j1; h1 is everyone's HR partner.
# Two levels of management, so skip-level access is tested, and two teams, so peers differ.
SMALL_ORG = Org(
    seed=0,
    teams=(
        Team(id="t1", name="T1", manager_id="m1", director_id="d1"),
        Team(id="t2", name="T2", manager_id="m2", director_id="d1"),
    ),
    employees=(
        _emp("h1", "hr_partner", None, "hr"),
        _emp("d1", "director", None, "directors"),
        _emp("m1", "manager", "d1", "managers"),
        _emp("m2", "manager", "d1", "managers"),
        _emp("i1", "ic", "m1", "team-t1"),
        _emp("i2", "ic", "m1", "team-t1"),
        _emp("j1", "ic", "m2", "team-t2"),
    ),
)


def every_visibility(org: Org) -> Mapping[str, Acl]:
    """One document per (subject, visibility, author) for every non-HR subject. Authors are
    the subject's manager (or HR at the top), the subject, and someone unrelated (j1, or i1
    when j1 is the subject), so the author rule is exercised against every visibility."""
    acls: dict[str, Acl] = {}
    for s in org.employees:
        if s.role == "hr_partner":
            continue
        boss = s.reports_to or s.hr_partner_id or s.id
        stranger = "i1" if s.id == "j1" else "j1"
        for visibility in get_args(Visibility.__value__):
            for author in dict.fromkeys((boss, s.id, stranger)):
                doc_id = f"{s.id}-{visibility}-by-{author}"
                acls[doc_id] = Acl(
                    doc_id=doc_id,
                    subject_employee_id=s.id,
                    author_id=author,
                    doc_type="review",
                    visibility=visibility,
                    org_unit="t1",
                )
    return acls


def without_peer_term(model: dict[str, Any]) -> dict[str, Any]:
    """Scott's first model's bug: peers dropped from peer_shared."""
    broken = copy.deepcopy(model)
    doc = next(t for t in broken["type_definitions"] if t["type"] == "document")
    union = doc["relations"]["can_read_peer"]["union"]
    union["child"] = [
        c
        for c in union["child"]
        if c.get("tupleToUserset", {}).get("computedUserset") != {"relation": "peer"}
    ]
    return broken
