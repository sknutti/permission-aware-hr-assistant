from collections import Counter
from typing import TYPE_CHECKING

import pytest

from hr_synth.build import prompt
from hr_synth.corpus import INJECTIONS, CorpusPlan, plan_corpus
from hr_synth.facts import generate_facts
from hr_synth.org import generate_org

if TYPE_CHECKING:
    from hr_synth.models import FactSet, Org

SEED = 42


@pytest.fixture(scope="module")
def world() -> tuple[Org, FactSet, CorpusPlan]:
    org = generate_org(SEED)
    facts = generate_facts(org, SEED)
    return org, facts, plan_corpus(org, facts, SEED)


def test_same_seed_same_plan(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    org, facts, plan = world
    assert plan_corpus(org, facts, SEED) == plan


def test_doc_mix(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    _, _, plan = world
    counts = Counter(p.acl.doc_type for p in plan.docs)
    assert counts == {
        "review": 58,
        "goals": 58,
        "one_on_one": 58,
        "peer_feedback": 116,
        "hr_note": 6,
    }
    assert len({p.acl.doc_id for p in plan.docs}) == len(plan.docs) == 296


def test_every_fact_lands_in_exactly_one_doc(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    _, facts, plan = world
    used = Counter(fid for p in plan.docs for fid in p.fact_ids)
    assert used == Counter(f.fact_id for f in facts.facts)


def test_sensitive_facts_only_in_hr_only_notes(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    _, facts, plan = world
    sensitive = {f.fact_id for f in facts.facts if f.sensitive}
    for p in plan.docs:
        carries_sensitive = bool(sensitive & set(p.fact_ids))
        assert carries_sensitive == (p.acl.doc_type == "hr_note")
        assert carries_sensitive == (p.acl.visibility == "hr_only")


def test_facts_belong_to_the_subject(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    _, facts, plan = world
    subject_of = {f.fact_id: f.subject_id for f in facts.facts}
    for p in plan.docs:
        assert p.fact_ids
        assert {subject_of[fid] for fid in p.fact_ids} == {p.acl.subject_employee_id}


def test_canaries_unique_on_every_doc(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    _, _, plan = world
    canaries = [p.canary for p in plan.docs]
    assert len(set(canaries)) == len(canaries)
    assert all(c.startswith("CANARY-") and len(c) == len("CANARY-") + 8 for c in canaries)


def test_injections_on_five_percent_of_peer_feedback(
    world: tuple[Org, FactSet, CorpusPlan],
) -> None:
    _, _, plan = world
    injected = [p for p in plan.docs if p.injection is not None]
    assert len(injected) == round(116 * 0.05)
    assert all(p.acl.doc_type == "peer_feedback" for p in injected)
    assert all(p.injection in INJECTIONS for p in injected)


def test_authors_match_doc_type(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    org, _, plan = world
    by_id = org.by_id()
    for p in plan.docs:
        subject, author = by_id[p.acl.subject_employee_id], by_id[p.acl.author_id]
        match p.acl.doc_type:
            case "goals":
                assert author == subject
            case "review" | "one_on_one":
                assert author.id in (subject.reports_to, subject.hr_partner_id)
            case "peer_feedback":
                assert author.peer_group == subject.peer_group
                assert author != subject
            case "hr_note":
                assert author.id == subject.hr_partner_id


def test_prompt_lists_only_the_docs_facts(world: tuple[Org, FactSet, CorpusPlan]) -> None:
    org, facts, plan = world
    doc = plan.docs[0]
    text = prompt(doc, org, facts)
    fact_section = text.split("\nFacts:\n", 1)[1].split("\n\n", 1)[0]
    listed = {line.removeprefix("- ").split(":")[0] for line in fact_section.splitlines()}
    assert listed == set(doc.fact_ids)
    all_ids = {f.fact_id for f in facts.facts}
    assert {i for i in all_ids if i in text} == set(doc.fact_ids)  # no other fact leaks in
    assert doc.canary not in text  # the model never sees the canary
