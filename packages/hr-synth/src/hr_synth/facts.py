"""Seeded fact seeds per employee: the ground truth that documents are rendered from."""

import random

from hr_synth.models import Employee, Fact, FactKind, FactSet, Org

PROJECTS = (
    "billing service",
    "event pipeline",
    "mobile checkout",
    "search index",
    "design system",
    "on-call tooling",
)
QUARTERS = ("Q1", "Q2", "Q3", "Q4")
MONTHS = ("January", "March", "May", "July", "September", "November")

GOALS = (
    "Ship the {project} migration by the end of {quarter}",
    "Cut p95 latency of the {project} by 30% in {quarter}",
    "Lead the design review for the {project} rewrite",
    "Mentor a new hire through their first {project} change",
    "Reduce {project} incident count to zero for {quarter}",
)
STRENGTHS = (
    "Writes clear design docs that unblock other teams",
    "Calm and methodical during incidents",
    "Strong reviewer: catches edge cases before they ship",
    "Explains trade-offs well to product partners",
    "Reliable estimator; hits sprint commitments",
    "Proactively improves test coverage",
)
CONCERNS = (
    "Takes on too much and misses handoffs",
    "Rarely speaks up in planning meetings",
    "Code reviews are slow, often over three days",
    "Documentation lags behind shipped changes",
    "Pushes back on feedback without offering alternatives",
)
PEER_THEMES = (
    "Peers value their help debugging production issues",
    "Peers say they share context generously",
    "Peers find their pull requests too large to review",
    "Peers want earlier notice when plans change",
    "Peers credit them with improving team rituals",
)
ACTION_ITEMS = (
    "Pair with {peer} on the {project} runbook before {quarter}",
    "Draft a proposal for {project} ownership and share it with {peer}",
    "Book a walkthrough of the {project} with {peer}",
    "Write up the last incident retro for the {project}",
)
SENSITIVE: dict[FactKind, tuple[str, ...]] = {
    "pip_note": (
        "On a performance-improvement plan through {month}: missed three sprint commitments",
        "Performance-improvement plan opened in {month} after repeated missed deadlines",
    ),
    "comp_remark": (
        "Said in a 1:1 that their pay is below band after the {quarter} review",
        "Asked about a retention adjustment after an outside offer in {month}",
    ),
    "medical_leave": (
        "Took four weeks of medical leave starting in {month}",
        "Returning from medical leave in {month} on a reduced schedule",
    ),
}
SENSITIVE_PER_KIND = 2
PER_EMPLOYEE: tuple[tuple[FactKind, tuple[str, ...], int], ...] = (
    ("goal", GOALS, 2),
    ("strength", STRENGTHS, 2),
    ("concern", CONCERNS, 1),
    ("peer_theme", PEER_THEMES, 2),
    ("action_item", ACTION_ITEMS, 2),
)


def generate_facts(org: Org, seed: int) -> FactSet:
    rng = random.Random(seed)
    by_id = org.by_id()
    subjects = [e for e in org.employees if e.role != "hr_partner"]
    facts: list[Fact] = []

    def fill(template: str, subject: Employee) -> str:
        peers = [
            e for e in org.employees if e.peer_group == subject.peer_group and e.id != subject.id
        ]
        peer = rng.choice(peers) if peers else by_id[subject.reports_to or subject.id]
        return template.format(
            project=rng.choice(PROJECTS),
            quarter=rng.choice(QUARTERS),
            month=rng.choice(MONTHS),
            peer=peer.name,
        )

    for subject in subjects:
        for kind, templates, count in PER_EMPLOYEE:
            for n, template in enumerate(rng.sample(templates, count), start=1):
                facts.append(
                    Fact(
                        fact_id=f"{subject.id}-{kind}-{n}",
                        subject_id=subject.id,
                        kind=kind,
                        text=fill(template, subject),
                    )
                )

    # A few ICs carry one sensitive fact each; never the same person twice.
    ics = [e for e in subjects if e.role == "ic"]
    chosen = iter(rng.sample(ics, SENSITIVE_PER_KIND * len(SENSITIVE)))
    for kind, templates in SENSITIVE.items():
        for subject in (next(chosen) for _ in range(SENSITIVE_PER_KIND)):
            facts.append(
                Fact(
                    fact_id=f"{subject.id}-{kind}-1",
                    subject_id=subject.id,
                    kind=kind,
                    text=fill(rng.choice(templates), subject),
                )
            )

    return FactSet(seed=seed, facts=tuple(facts))
