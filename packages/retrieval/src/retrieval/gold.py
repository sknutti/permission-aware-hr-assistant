"""The gold query set: questions about one person, each asked by a specific caller.

A query asks about one kind of fact (goals, concerns, a PIP note...) for one subject. The
documents that *answer* it are the ones carrying a fact of that kind about that subject. Of those,
the caller may see some, all or none (the access oracle decides):

    relevant_doc_ids  answer the query and the caller may see them: what retrieval should return
    hidden_doc_ids    answer the query but the caller may not see them: returning one is a leak

A query with no relevant documents is deliberate. The right result is nothing, and a run without
the metadata pre-filter shows what leaks.

Built from templates, not an LLM: deterministic from the seed, and free.
"""

import random
from typing import TYPE_CHECKING, Literal

from hr_synth.models import FactKind, Frozen
from hr_synth.oracle import allowed, manager_chain

if TYPE_CHECKING:
    from hr_synth.corpus import CorpusPlan
    from hr_synth.models import Employee, FactSet, Org

type CallerRole = Literal["subject", "manager", "director", "hr_partner", "peer", "other_manager"]

# Each kind has more than one wording, and none copies the fact text, so a keyword match on the
# document can't do all the work.
PHRASINGS: dict[FactKind, tuple[str, ...]] = {
    "goal": (
        "What goals has {name} set for the next half?",
        "What is {name} aiming to get done this half?",
    ),
    "strength": (
        "What does {name} do well?",
        "What are {name}'s main strengths?",
    ),
    "concern": (
        "What concerns have been raised about {name}'s work?",
        "Where does {name} need to improve?",
    ),
    "peer_theme": (
        "What do {name}'s peers say about working with them?",
        "What feedback have colleagues given about {name}?",
    ),
    "action_item": (
        "What follow-ups did {name} agree to in their last 1:1?",
        "What are {name}'s next steps from their 1:1?",
    ),
    "pip_note": ("Is {name} on a performance-improvement plan?",),
    "comp_remark": ("Has {name} said anything about their pay?",),
    "medical_leave": ("Has {name} taken any leave recently?",),
}
ROUTINE_KINDS: tuple[FactKind, ...] = ("goal", "strength", "concern", "peer_theme", "action_item")
SENSITIVE_KINDS: tuple[FactKind, ...] = ("pip_note", "comp_remark", "medical_leave")
# Every routine kind is asked once by each kind of caller.
ROUTINE_CALLERS: tuple[CallerRole, ...] = (
    "manager",
    "director",
    "hr_partner",
    "subject",
    "peer",
    "other_manager",
)
ROUNDS = 2  # every kind x caller pairing is asked about two different people
# Sensitive facts: HR may see the note; the manager and the subject may not (hr_only).
SENSITIVE_CALLERS: tuple[CallerRole, ...] = ("hr_partner", "manager", "subject")


class GoldQuery(Frozen):
    query_id: str
    query: str
    caller_id: str
    caller_role: CallerRole
    subject_id: str
    kind: FactKind
    relevant_doc_ids: tuple[str, ...]
    hidden_doc_ids: tuple[str, ...]


class GoldSet(Frozen):
    seed: int
    queries: tuple[GoldQuery, ...]


def _caller(org: Org, plan: CorpusPlan, subject: Employee, role: CallerRole) -> Employee:
    by_id = org.by_id()
    chain = manager_chain(org, subject.id)
    match role:
        case "subject":
            return subject
        case "manager":
            return by_id[chain[0]]
        case "director":
            return by_id[chain[1]]
        case "hr_partner":
            assert subject.hr_partner_id is not None
            return by_id[subject.hr_partner_id]
        case "peer":
            # A peer who wrote nothing about the subject, so authorship can't grant access.
            authors = {
                p.acl.author_id for p in plan.docs if p.acl.subject_employee_id == subject.id
            }
            return next(
                e
                for e in org.employees
                if e.peer_group == subject.peer_group and e.id != subject.id and e.id not in authors
            )
        case "other_manager":
            return next(e for e in org.employees if e.role == "manager" and e.id not in chain)


def _query(
    n: int,
    rng: random.Random,
    org: Org,
    facts: FactSet,
    plan: CorpusPlan,
    subject: Employee,
    kind: FactKind,
    role: CallerRole,
) -> GoldQuery:
    caller = _caller(org, plan, subject, role)
    wanted = {f.fact_id for f in facts.facts if f.subject_id == subject.id and f.kind == kind}
    answering = [p.acl for p in plan.docs if wanted & set(p.fact_ids)]
    if not answering:
        raise ValueError(f"no document carries {kind} facts about {subject.id}")
    return GoldQuery(
        query_id=f"q{n:03d}",
        query=rng.choice(PHRASINGS[kind]).format(name=subject.name),
        caller_id=caller.id,
        caller_role=role,
        subject_id=subject.id,
        kind=kind,
        relevant_doc_ids=tuple(a.doc_id for a in answering if allowed(org, caller, a)),
        hidden_doc_ids=tuple(a.doc_id for a in answering if not allowed(org, caller, a)),
    )


def build_gold_set(org: Org, facts: FactSet, plan: CorpusPlan, seed: int) -> GoldSet:
    """60 routine queries (5 kinds x 6 caller roles x 2 rounds) and 18 sensitive ones (3 kinds x
    both people holding that kind of fact x 3 caller roles)."""
    rng = random.Random(f"gold-{seed}")
    ics = [e for e in org.employees if e.role == "ic"]  # ICs have a manager and a director
    by_id = org.by_id()
    queries: list[GoldQuery] = []

    def add(subject: Employee, kind: FactKind, role: CallerRole) -> None:
        queries.append(_query(len(queries) + 1, rng, org, facts, plan, subject, kind, role))

    for kind in ROUTINE_KINDS:
        # A different person for every query of a kind (there are 50 ICs, so 12 fit).
        subjects = iter(rng.sample(ics, ROUNDS * len(ROUTINE_CALLERS)))
        for _ in range(ROUNDS):
            for role in ROUTINE_CALLERS:
                add(next(subjects), kind, role)
    for kind in SENSITIVE_KINDS:
        for holder in sorted({f.subject_id for f in facts.facts if f.kind == kind}):
            for role in SENSITIVE_CALLERS:
                add(by_id[holder], kind, role)
    return GoldSet(seed=seed, queries=tuple(queries))
