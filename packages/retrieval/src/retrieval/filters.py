"""Metadata pre-filters over the ACL columns, from loosest to exact.

    none     no filter
    subject  subject_employee_id IN (subjects with any document the caller may see). One
             relation set, as an OpenFGA ListObjects of subjects would give. Coarse: a peer's
             goals admit every other document about that peer.
    exact    the access table, written over the ACL columns: five clauses OR-ed together, each
             a subject set AND a visibility set. Equivalent to the oracle (tested on every
             user x document pair), and within a KB filter's limit of 5 filters per orAll.

Even the exact filter is a pre-filter, not the authorization: ACLs in the index go stale until
the next sync, so Phase 3 still re-checks every returned chunk.
"""

from typing import TYPE_CHECKING, Literal

from hr_synth.models import Frozen
from hr_synth.oracle import allowed, manager_chain

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from hr_synth.corpus import Acl
    from hr_synth.models import Org

type Prefilter = Literal["none", "subject", "exact"]
PREFILTERS: tuple[Prefilter, ...] = ("none", "subject", "exact")


class AccessScope(Frozen):
    """The caller's relation sets, from which the exact filter is built."""

    user_id: str
    chain_subjects: frozenset[str]  # subjects the caller manages, directly or up the chain
    hr_subjects: frozenset[str]  # subjects whose HR partner the caller is
    peer_subjects: frozenset[str]  # subjects in the caller's peer group, the caller included


def access_scope(org: Org, user_id: str) -> AccessScope:
    by_id = org.by_id()
    user = by_id[user_id]
    return AccessScope(
        user_id=user_id,
        chain_subjects=frozenset(
            e.id for e in org.employees if user_id in manager_chain(org, e.id)
        ),
        hr_subjects=frozenset(e.id for e in org.employees if e.hr_partner_id == user_id),
        peer_subjects=frozenset(e.id for e in org.employees if e.peer_group == user.peer_group),
    )


def exact_allows(scope: AccessScope, acl: Acl) -> bool:
    """The exact filter as Python, clause for clause with exact_sql."""
    s, v = acl.subject_employee_id, acl.visibility
    return (
        acl.author_id == scope.user_id
        or (s == scope.user_id and v in ("self", "manager_chain", "peer_shared"))
        or (s in scope.chain_subjects | scope.hr_subjects and v in ("manager_chain", "peer_shared"))
        or (s in scope.hr_subjects and v == "hr_only")
        or (s in scope.peer_subjects and v == "peer_shared")
    )


def _in(ids: Iterable[str]) -> str:
    return "(" + ", ".join(f"'{i}'" for i in sorted(ids)) + ")"


def exact_sql(scope: AccessScope) -> str:
    u = scope.user_id
    clauses = [
        f"author_id = '{u}'",
        f"(subject_employee_id = '{u}' AND visibility IN ('self', 'manager_chain', 'peer_shared'))",
    ]
    if supervised := scope.chain_subjects | scope.hr_subjects:
        clauses.append(
            f"(subject_employee_id IN {_in(supervised)}"
            " AND visibility IN ('manager_chain', 'peer_shared'))"
        )
    if scope.hr_subjects:
        clauses.append(
            f"(subject_employee_id IN {_in(scope.hr_subjects)} AND visibility = 'hr_only')"
        )
    if scope.peer_subjects:
        clauses.append(
            f"(subject_employee_id IN {_in(scope.peer_subjects)} AND visibility = 'peer_shared')"
        )
    return " OR ".join(clauses)


def subject_sql(org: Org, user_id: str, acls: Sequence[Acl]) -> str:
    user = org.by_id()[user_id]
    subjects = {a.subject_employee_id for a in acls if allowed(org, user, a)}
    return f"subject_employee_id IN {_in(subjects)}"


def prefilter_sql(kind: Prefilter, org: Org, user_id: str, acls: Sequence[Acl]) -> str | None:
    match kind:
        case "none":
            return None
        case "subject":
            return subject_sql(org, user_id, acls)
        case "exact":
            return exact_sql(access_scope(org, user_id))
