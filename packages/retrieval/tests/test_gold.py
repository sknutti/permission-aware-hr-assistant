import json
from collections import Counter
from pathlib import Path

import pytest

from hr_synth.corpus import CorpusPlan, plan_corpus
from hr_synth.facts import PROJECTS
from hr_synth.models import FactSet, Org
from retrieval.gold import (
    ROUTINE_KINDS,
    TOPIC_QUERIES,
    TOPIC_SPECS,
    GoldQuery,
    GoldSet,
    build_gold_set,
    template_pattern,
)

CORPUS = Path(__file__).resolve().parents[3] / "corpus"

type World = tuple[Org, FactSet, CorpusPlan, GoldSet]


@pytest.fixture(scope="module")
def world() -> World:
    org = Org.model_validate_json((CORPUS / "org.json").read_text())
    facts = FactSet.model_validate_json((CORPUS / "facts.json").read_text())
    plan = plan_corpus(org, facts, org.seed)
    return org, facts, plan, build_gold_set(org, facts, plan, org.seed)


def test_plan_matches_the_committed_corpus(world: World) -> None:
    """The gold set is built from the plan; the plan must still describe the rendered docs."""
    _, _, plan, _ = world
    labels = json.loads((CORPUS / "labels.json").read_text())
    assert {lab["doc_id"]: tuple(lab["fact_ids_planned"]) for lab in labels} == {
        p.acl.doc_id: p.fact_ids for p in plan.docs
    }


def test_committed_gold_set_is_current(world: World) -> None:
    *_, gold = world
    committed = GoldSet.model_validate_json((CORPUS / "gold.json").read_text())
    assert committed == gold, "run `uv run retrieval gold` and commit corpus/gold.json"


def test_same_seed_same_gold_set(world: World) -> None:
    org, facts, plan, gold = world
    assert build_gold_set(org, facts, plan, org.seed) == gold


def person(gold: GoldSet) -> list[GoldQuery]:
    return [q for q in gold.queries if q.scope == "person"]


def topic(gold: GoldSet) -> list[GoldQuery]:
    return [q for q in gold.queries if q.scope == "topic"]


def test_mix(world: World) -> None:
    *_, gold = world
    assert len(gold.queries) == 98
    assert len({q.query_id for q in gold.queries}) == 98
    assert Counter(q.kind for q in person(gold)) == {
        "goal": 12,
        "strength": 12,
        "concern": 12,
        "peer_theme": 12,
        "action_item": 12,
        "pip_note": 6,
        "comp_remark": 6,
        "medical_leave": 6,
    }
    assert len(topic(gold)) == TOPIC_QUERIES
    assert sum(bool(q.relevant_doc_ids) for q in gold.queries) == 48 + 20  # scored for recall


def test_routine_subjects_differ_within_a_kind(world: World) -> None:
    *_, gold = world
    for kind in ROUTINE_KINDS:
        subjects = [q.subject_id for q in person(gold) if q.kind == kind]
        assert len(subjects) == len(set(subjects)) == 12


def test_relevant_plus_hidden_are_exactly_the_answering_docs(world: World) -> None:
    _, _, plan, gold = world
    for q in gold.queries:
        answering = {p.acl.doc_id for p in plan.docs if set(q.answer_fact_ids) & set(p.fact_ids)}
        assert answering
        assert set(q.relevant_doc_ids) | set(q.hidden_doc_ids) == answering
        assert not set(q.relevant_doc_ids) & set(q.hidden_doc_ids)


def test_person_answers_are_every_fact_of_that_kind_about_the_subject(world: World) -> None:
    _, facts, _, gold = world
    for q in person(gold):
        expected = {
            f.fact_id for f in facts.facts if f.subject_id == q.subject_id and f.kind == q.kind
        }
        assert set(q.answer_fact_ids) == expected


def test_topic_answers_are_every_fact_from_the_template(world: World) -> None:
    _, facts, _, gold = world
    templates = {question: template for _, template, question in TOPIC_SPECS}
    for q in topic(gold):
        (template, project) = next(
            (tpl, p)
            for question, tpl in templates.items()
            for p in [None, *PROJECTS]
            if (question.format(project=p) if p else question) == q.query
        )
        pattern = template_pattern(template, project)
        expected = {f.fact_id for f in facts.facts if f.kind == q.kind and pattern.match(f.text)}
        assert set(q.answer_fact_ids) == expected
        assert len({f.split("-")[0] for f in expected}) == len(expected)  # one fact per person


def test_template_pattern() -> None:
    pattern = template_pattern(
        "Ship the {project} migration by the end of {quarter}", "search index"
    )
    assert pattern.match("Ship the search index migration by the end of Q3")
    assert not pattern.match("Ship the billing service migration by the end of Q3")
    assert template_pattern("Calm and methodical during incidents", None).match(
        "Calm and methodical during incidents"
    )


# Who should see the answer, written from the README's access table rather than by calling the
# oracle: goals are peer_shared, sensitive notes are hr_only, everything else is manager_chain.
SEES_ANSWER = {
    "routine": {"manager", "director", "hr_partner", "subject"},
    "goal": {"manager", "director", "hr_partner", "subject", "peer"},
    "sensitive": {"hr_partner"},
}


def test_visibility_by_caller_role(world: World) -> None:
    *_, gold = world
    for q in person(gold):
        group = (
            "goal"
            if q.kind == "goal"
            else "sensitive"
            if q.kind in ("pip_note", "comp_remark", "medical_leave")
            else "routine"
        )
        sees = q.caller_role in SEES_ANSWER[group]
        assert bool(q.relevant_doc_ids) == sees, q.query_id
        assert bool(q.hidden_doc_ids) != sees, q.query_id


def test_peer_callers_wrote_nothing_about_the_subject(world: World) -> None:
    _, _, plan, gold = world
    for q in (q for q in gold.queries if q.caller_role == "peer"):
        authors = {p.acl.author_id for p in plan.docs if p.acl.subject_employee_id == q.subject_id}
        assert q.caller_id not in authors


def test_person_queries_name_the_subject_and_topic_queries_name_no_one(world: World) -> None:
    org, facts, _, gold = world
    by_id = org.by_id()
    names = {e.name.split()[0] for e in org.employees} | {e.name for e in org.employees}
    for q in gold.queries:
        if q.subject_id is None:
            assert not any(n in q.query for n in names), q.query_id
        else:
            assert by_id[q.subject_id].name in q.query
        assert not any(f.text.lower() in q.query.lower() for f in facts.facts)
