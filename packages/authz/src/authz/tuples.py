"""The org and the documents' ACLs as OpenFGA relationship tuples (see model.fga).

Pure: no network. Each document gets one `about_*` tuple, picked by its visibility, so the
model can decide who reads it without an if-statement.
"""

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from hr_synth.corpus import Acl, Visibility
    from hr_synth.models import Org

ABOUT: dict[Visibility, str] = {
    "self": "about_self",
    "manager_chain": "about_mc",
    "hr_only": "about_hr",
    "peer_shared": "about_peer",
}


class Tuple(NamedTuple):
    user: str
    relation: str
    object: str


def employee(emp_id: str) -> str:
    return f"employee:{emp_id}"


def document(doc_id: str) -> str:
    return f"document:{doc_id}"


def org_tuples(org: Org) -> Iterable[Tuple]:
    for e in org.employees:
        me = employee(e.id)
        yield Tuple(me, "itself", me)  # OpenFGA can't compare users; can_summarize needs this
        if e.reports_to is not None:
            yield Tuple(employee(e.reports_to), "manager", me)
        if e.hr_partner_id is not None:
            yield Tuple(employee(e.hr_partner_id), "hr_partner", me)
        group = f"peer_group:{e.peer_group}"
        yield Tuple(group, "peer_group", me)
        yield Tuple(me, "member", group)


def doc_tuples(acls: Iterable[Acl]) -> Iterable[Tuple]:
    for acl in acls:
        doc = document(acl.doc_id)
        yield Tuple(employee(acl.author_id), "author", doc)
        yield Tuple(employee(acl.subject_employee_id), ABOUT[acl.visibility], doc)


def tuples(org: Org, acls: Mapping[str, Acl]) -> list[Tuple]:
    return [*org_tuples(org), *doc_tuples(acls.values())]
