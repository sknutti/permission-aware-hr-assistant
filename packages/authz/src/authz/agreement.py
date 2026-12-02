"""Does OpenFGA agree with the access oracle on every employee x document pair?

The oracle (hr_synth.oracle.allowed) is the spec. Every pair where OpenFGA's `viewer` check
differs from it is a bug in the model or in the tuples.
"""

from typing import TYPE_CHECKING, NamedTuple

from authz.fga import check_all
from authz.tuples import Tuple, document, employee
from hr_synth.oracle import allowed, may_summarize

if TYPE_CHECKING:
    from collections.abc import Mapping

    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.corpus import Acl
    from hr_synth.models import Org


class Disagreement(NamedTuple):
    employee_id: str
    doc_id: str
    oracle: bool
    fga: bool
    visibility: str


class SummaryDisagreement(NamedTuple):
    user_id: str
    subject_id: str
    oracle: bool
    fga: bool


class Agreement(NamedTuple):
    pairs: int
    allowed: int  # pairs the oracle allows
    disagreements: list[Disagreement]


def agreement(client: OpenFgaClient, org: Org, acls: Mapping[str, Acl]) -> Agreement:
    pairs = [(e, acl) for e in org.employees for acl in acls.values()]
    checks = [Tuple(employee(e.id), "viewer", document(acl.doc_id)) for e, acl in pairs]
    expected = [allowed(org, e, acl) for e, acl in pairs]
    got = check_all(client, checks)
    disagreements = [
        Disagreement(e.id, acl.doc_id, want, have, acl.visibility)
        for (e, acl), want, have in zip(pairs, expected, got, strict=True)
        if want != have
    ]
    return Agreement(len(pairs), sum(expected), disagreements)


def summary_agreement(client: OpenFgaClient, org: Org) -> list[SummaryDisagreement]:
    """Every employee x employee pair where OpenFGA's `can_summarize` differs from the oracle."""
    pairs = [(u.id, s.id) for u in org.employees for s in org.employees]
    checks = [Tuple(employee(u), "can_summarize", employee(s)) for u, s in pairs]
    got = check_all(client, checks)
    return [
        SummaryDisagreement(u, s, want, have)
        for (u, s), have in zip(pairs, got, strict=True)
        if (want := may_summarize(org, u, s)) != have
    ]
