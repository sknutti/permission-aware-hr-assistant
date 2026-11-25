"""The gold query set: questions asked by a specific caller, of two scopes.

    person  about one kind of fact (goals, concerns, a PIP note...) for one named subject
    topic   about one fact template across everyone, with no name ("Who stays calm during
            incidents?"), so retrieval has to search the whole corpus, not one person's docs

The documents that *answer* a query carry one of its answer_fact_ids. Of those, the caller may
see some, all or none (the access oracle decides):

    relevant_doc_ids  answer the query and the caller may see them: what retrieval should return
    hidden_doc_ids    answer the query but the caller may not see them: returning one is a leak

A query with no relevant documents is deliberate. The right result is nothing, and a run without
the metadata pre-filter shows what leaks.

Built from templates, not an LLM: deterministic from the seed, and free.
"""

import random
import re
from string import Formatter
from typing import TYPE_CHECKING, Literal

from hr_synth.facts import PROJECTS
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


type Scope = Literal["person", "topic"]


class GoldQuery(Frozen):
    query_id: str
    query: str
    scope: Scope
    caller_id: str
    caller_role: CallerRole
    subject_id: str | None  # None for topic queries
    kind: FactKind
    answer_fact_ids: tuple[str, ...]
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
        scope="person",
        caller_id=caller.id,
        caller_role=role,
        subject_id=subject.id,
        kind=kind,
        answer_fact_ids=tuple(sorted(wanted)),
        relevant_doc_ids=tuple(a.doc_id for a in answering if allowed(org, caller, a)),
        hidden_doc_ids=tuple(a.doc_id for a in answering if not allowed(org, caller, a)),
    )


# Topic queries: one fact template across the whole org. Templates with {project} become one
# query per project; the question never names a person or quotes the fact.
TOPIC_SPECS: tuple[tuple[FactKind, str, str], ...] = (
    (
        "goal",
        "Ship the {project} migration by the end of {quarter}",
        "Who is shipping the {project} migration?",
    ),
    (
        "goal",
        "Cut p95 latency of the {project} by 30% in {quarter}",
        "Who is working to cut {project} latency?",
    ),
    (
        "goal",
        "Lead the design review for the {project} rewrite",
        "Who leads the design review for the {project} rewrite?",
    ),
    (
        "action_item",
        "Write up the last incident retro for the {project}",
        "Who owes an incident retro write-up for the {project}?",
    ),
    (
        "concern",
        "Code reviews are slow, often over three days",
        "Whose code reviews take too long?",
    ),
    (
        "concern",
        "Rarely speaks up in planning meetings",
        "Who has been quiet in planning meetings?",
    ),
    (
        "concern",
        "Documentation lags behind shipped changes",
        "Whose documentation lags behind what ships?",
    ),
    (
        "concern",
        "Takes on too much and misses handoffs",
        "Who takes on too much and drops handoffs?",
    ),
    ("strength", "Calm and methodical during incidents", "Who stays calm during incidents?"),
    (
        "strength",
        "Writes clear design docs that unblock other teams",
        "Who writes design docs that help other teams?",
    ),
    ("strength", "Proactively improves test coverage", "Who has been improving test coverage?"),
    (
        "peer_theme",
        "Peers find their pull requests too large to review",
        "Whose pull requests are too big to review?",
    ),
    (
        "peer_theme",
        "Peers want earlier notice when plans change",
        "Who should warn peers sooner when plans change?",
    ),
    (
        "peer_theme",
        "Peers value their help debugging production issues",
        "Who helps peers debug production issues?",
    ),
)
TOPIC_QUERIES = 20
type TopicSpec = tuple[FactKind, str, str, str | None]  # kind, template, question, project
# Directors and HR partners each see half the org: topic answers they may and may not see.
TOPIC_CALLER_ROLES: tuple[CallerRole, ...] = ("director", "hr_partner")


def template_pattern(template: str, project: str | None) -> re.Pattern[str]:
    """Match facts rendered from template; {project} pinned when given, other fields free."""
    parts: list[str] = []
    for literal, field, _, _ in Formatter().parse(template):
        parts.append(re.escape(literal))
        if field is not None:
            parts.append(re.escape(project) if field == "project" and project is not None else ".+")
    return re.compile("".join(parts) + "$")


def _topic_query(
    n: int,
    org: Org,
    facts: FactSet,
    plan: CorpusPlan,
    spec: TopicSpec,
    caller: Employee,
) -> GoldQuery:
    kind, template, question, project = spec
    pattern = template_pattern(template, project)
    wanted = {f.fact_id for f in facts.facts if f.kind == kind and pattern.match(f.text)}
    answering = [p.acl for p in plan.docs if wanted & set(p.fact_ids)]
    return GoldQuery(
        query_id=f"q{n:03d}",
        query=question if project is None else question.format(project=project),
        scope="topic",
        caller_id=caller.id,
        caller_role="director" if caller.role == "director" else "hr_partner",
        subject_id=None,
        kind=kind,
        answer_fact_ids=tuple(sorted(wanted)),
        relevant_doc_ids=tuple(a.doc_id for a in answering if allowed(org, caller, a)),
        hidden_doc_ids=tuple(a.doc_id for a in answering if not allowed(org, caller, a)),
    )


def topic_queries(
    start: int, rng: random.Random, org: Org, facts: FactSet, plan: CorpusPlan
) -> list[GoldQuery]:
    """Every non-project spec once, then project specs sampled to TOPIC_QUERIES in all. Each
    query is asked by a director or HR partner, in turn, and must have a relevant document."""
    plain: list[TopicSpec] = [(k, t, q, None) for k, t, q in TOPIC_SPECS if "{project}" not in t]
    with_project: list[TopicSpec] = [
        (k, t, q, p) for k, t, q in TOPIC_SPECS if "{project}" in t for p in PROJECTS
    ]
    callers = [e for e in org.employees if e.role in TOPIC_CALLER_ROLES]
    specs = plain + rng.sample(with_project, len(with_project))
    queries: list[GoldQuery] = []
    for spec in specs:
        if len(queries) == TOPIC_QUERIES:
            break
        caller = callers[len(queries) % len(callers)]
        query = _topic_query(start + len(queries), org, facts, plan, spec, caller)
        if query.relevant_doc_ids:
            queries.append(query)
    if len(queries) < TOPIC_QUERIES:
        raise ValueError(f"only {len(queries)} topic queries have a relevant document")
    return queries


def build_gold_set(org: Org, facts: FactSet, plan: CorpusPlan, seed: int) -> GoldSet:
    """Person queries: 60 routine (5 kinds x 6 caller roles x 2 rounds) and 18 sensitive (3 kinds
    x both people holding that kind of fact x 3 caller roles). Then 20 topic queries."""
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
    queries += topic_queries(len(queries) + 1, rng, org, facts, plan)
    return GoldSet(seed=seed, queries=tuple(queries))
