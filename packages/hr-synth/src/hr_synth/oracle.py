"""The access oracle: who may read a document, in plain Python.

It encodes the rules independently of any authorization engine, so later phases can check
OpenFGA/Cedar decisions and retrieval filters against it.

| visibility    | subject | author | manager chain | HR partner | peer group |
|---------------|---------|--------|---------------|------------|------------|
| self          | yes     | yes    | no            | no         | no         |
| manager_chain | yes     | yes    | yes           | yes        | no         |
| hr_only       | no      | yes    | no            | yes        | no         |
| peer_shared   | yes     | yes    | yes           | yes        | yes        |
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hr_synth.corpus import Acl
    from hr_synth.models import Employee, Org


def manager_chain(org: Org, employee_id: str) -> list[str]:
    """Everyone above the employee, nearest first."""
    by_id = org.by_id()
    chain: list[str] = []
    boss = by_id[employee_id].reports_to
    while boss is not None:
        if boss in chain:
            raise ValueError(f"reporting cycle through {boss}")
        chain.append(boss)
        boss = by_id[boss].reports_to
    return chain


def allowed(org: Org, user: Employee, doc: Acl) -> bool:
    if user.id == doc.author_id:
        return True
    subject = org.by_id()[doc.subject_employee_id]
    is_subject = user.id == subject.id
    is_hr_partner = user.id == subject.hr_partner_id
    in_chain = user.id in manager_chain(org, subject.id)
    match doc.visibility:
        case "self":
            return is_subject
        case "hr_only":
            return is_hr_partner
        case "manager_chain":
            return is_subject or in_chain or is_hr_partner
        case "peer_shared":
            is_peer = user.peer_group == subject.peer_group
            return is_subject or in_chain or is_hr_partner or is_peer


def may_summarize(org: Org, user_id: str, subject_id: str) -> bool:
    """Who may ask for a summary of an employee's feedback: the employee, anyone above them,
    and their HR partner. Peers may read peer_shared documents but may not ask for a summary.
    What the summary may draw on is still decided per document by `allowed`."""
    subject = org.by_id()[subject_id]
    return (
        user_id == subject.id
        or user_id == subject.hr_partner_id
        or user_id in manager_chain(org, subject.id)
    )
