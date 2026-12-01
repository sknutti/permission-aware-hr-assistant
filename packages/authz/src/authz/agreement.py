"""Does OpenFGA agree with the access oracle on every employee x document pair?

The oracle (hr_synth.oracle.allowed) is the spec. Every pair where OpenFGA's `viewer` check
differs from it is a bug in the model or in the tuples.
"""

from typing import TYPE_CHECKING, NamedTuple

from authz.fga import check_all
from authz.tuples import Tuple, document, employee
from hr_synth.oracle import allowed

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
