from collections import Counter
from typing import TYPE_CHECKING

import pytest

from hr_synth.cli import main
from hr_synth.facts import generate_facts
from hr_synth.models import SENSITIVE_KINDS, Org
from hr_synth.org import generate_org

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(scope="module")
def org() -> Org:
    return generate_org(42)


def test_same_seed_same_bytes() -> None:
    a, b = generate_org(42), generate_org(42)
    assert a.model_dump_json() == b.model_dump_json()
    assert generate_facts(a, 42).model_dump_json() == generate_facts(b, 42).model_dump_json()


def test_different_seed_different_org() -> None:
    assert generate_org(42).model_dump_json() != generate_org(43).model_dump_json()


def test_org_shape(org: Org) -> None:
    roles = Counter(e.role for e in org.employees)
    assert roles == {"director": 2, "manager": 6, "hr_partner": 2, "ic": 50}
    assert len(org.teams) == 6
    assert len({e.id for e in org.employees}) == 60
    assert len({e.email for e in org.employees}) == 60


def test_reporting_lines(org: Org) -> None:
    by_id = org.by_id()
    for e in org.employees:
        boss = by_id[e.reports_to] if e.reports_to is not None else None
        match e.role:
            case "ic":
                assert boss is not None and boss.role == "manager" and boss.team_id == e.team_id
            case "manager":
                assert boss is not None and boss.role == "director"
            case "director" | "hr_partner":
                assert boss is None
        if e.role != "hr_partner":
            assert e.hr_partner_id is not None and by_id[e.hr_partner_id].role == "hr_partner"


def test_facts(org: Org) -> None:
    facts = generate_facts(org, 42).facts
    assert len({f.fact_id for f in facts}) == len(facts)
    subjects = {e.id for e in org.employees if e.role != "hr_partner"}
    assert {f.subject_id for f in facts} == subjects
    sensitive = [f for f in facts if f.sensitive]
    assert Counter(f.kind for f in sensitive) == dict.fromkeys(SENSITIVE_KINDS, 2)
    assert len({f.subject_id for f in sensitive}) == len(sensitive)  # one per person


@pytest.mark.parametrize("seed", [1, 42, 2026])
def test_cli_reproduces_files(tmp_path: Path, seed: int) -> None:
    main(["generate", "--seed", str(seed), "--out", str(tmp_path / "a")])
    main(["generate", "--seed", str(seed), "--out", str(tmp_path / "b")])
    for name in ("org.json", "facts.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
