"""Metadata pre-filters over the ACL columns, from loosest to exact.

    none     no filter
    subject  subject_employee_id IN (subjects with any document the caller may see). One
             relation set, as an OpenFGA ListObjects of subjects would give. Coarse: a peer's
             goals admit every other document about that peer.
    exact    the access table, written over the ACL columns: up to five clauses OR-ed together,
             each a field set AND (optionally) a visibility set. Equivalent to the oracle (tested
             on every user x document pair), and within a KB filter's limit of 5 filters per orAll.

The exact clauses are defined once (exact_clauses) and rendered three ways: as Python
(exact_allows), as LanceDB SQL (exact_sql) and as a Bedrock KB RetrievalFilter (kb.exact_filter).

Even the exact filter is a pre-filter, not the authorization: ACLs in the index go stale until
the next sync, so Phase 3 still re-checks every returned chunk.
"""

from typing import TYPE_CHECKING, Literal

from hr_synth.corpus import Visibility
from hr_synth.models import Frozen
from hr_synth.oracle import allowed, manager_chain

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from hr_synth.corpus import Acl
    from hr_synth.models import Org

# The ACL columns every index stores beside each chunk, filterable: the twin, the KB sidecars.
ACL_FIELDS = ("subject_employee_id", "author_id", "doc_type", "visibility", "org_unit")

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


type ClauseField = Literal["author_id", "subject_employee_id"]


class Clause(Frozen):
    """field IN values, AND visibility IN visibilities (any visibility when None)."""

    field: ClauseField
    values: tuple[str, ...]  # sorted, never empty
    visibilities: tuple[Visibility, ...] | None


def exact_clauses(scope: AccessScope) -> list[Clause]:
    u = scope.user_id
    clauses = [
        Clause(field="author_id", values=(u,), visibilities=None),
        Clause(
            field="subject_employee_id",
            values=(u,),
            visibilities=("self", "manager_chain", "peer_shared"),
        ),
    ]
    if supervised := scope.chain_subjects | scope.hr_subjects:
        clauses.append(
            Clause(
                field="subject_employee_id",
                values=tuple(sorted(supervised)),
                visibilities=("manager_chain", "peer_shared"),
            )
        )
    if scope.hr_subjects:
        clauses.append(
            Clause(
                field="subject_employee_id",
                values=tuple(sorted(scope.hr_subjects)),
                visibilities=("hr_only",),
            )
        )
    if scope.peer_subjects:
        clauses.append(
            Clause(
                field="subject_employee_id",
                values=tuple(sorted(scope.peer_subjects)),
                visibilities=("peer_shared",),
            )
        )
    return clauses


def clause_allows(clause: Clause, acl: Acl) -> bool:
    return getattr(acl, clause.field) in clause.values and (
        clause.visibilities is None or acl.visibility in clause.visibilities
    )


def exact_allows(scope: AccessScope, acl: Acl) -> bool:
    return any(clause_allows(c, acl) for c in exact_clauses(scope))


def _in(ids: Iterable[str]) -> str:
    return "(" + ", ".join(f"'{i}'" for i in sorted(ids)) + ")"


def _clause_sql(clause: Clause) -> str:
    field = f"{clause.field} IN {_in(clause.values)}"
    if clause.visibilities is None:
        return field
    return f"({field} AND visibility IN {_in(clause.visibilities)})"


def exact_sql(scope: AccessScope) -> str:
    return " OR ".join(_clause_sql(c) for c in exact_clauses(scope))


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
