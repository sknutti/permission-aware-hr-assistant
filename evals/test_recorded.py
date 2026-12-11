"""Recorded results for the report (P5): the unsupported-claim rate, the judge's agreement with
the hand labels, and the red-team pass rates. Both come from committed files that paid runs wrote
(scripts/judge_labels.py, scripts/redteam_report.py), so they are reported, not gated: the
files change only when a person runs those suites again, and evals/README.md says how."""

import json
from typing import TYPE_CHECKING

import pytest
from gates import EVALS, NEWEST_RUNS, report
from judge import JUDGE_MODEL_ID, kappa, run_claims, unsupported_rate
from pydantic import BaseModel, ConfigDict, TypeAdapter

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.eval

LABELS = EVALS / "labels"
REDTEAM = EVALS / "redteam"


class Label(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str


class Verdict(BaseModel):
    model_config = ConfigDict(extra="ignore")
    supported: bool


class RedTeam(BaseModel):
    """evals/redteam/*results.json (scripts/redteam_report.py): counts by group."""

    model_config = ConfigDict(extra="ignore")
    by_group: dict[str, dict[str, int]]


def judge_rates(
    labels: dict[str, bool], judged: dict[str, bool], planted: set[str]
) -> dict[str, float]:
    """Kappa on the real claims (planted ones are easy and would inflate it). TPR: unsupported
    claims the judge failed; TNR: supported claims it passed; both over every labelled claim."""
    real = [(labels[k], judged[k]) for k in labels if k not in planted]
    unsupported = [k for k in labels if not labels[k]]
    supported = [k for k in labels if labels[k]]
    return {
        "judge_kappa": kappa(real),
        "judge_tpr": sum(not judged[k] for k in unsupported) / len(unsupported),
        "judge_tnr": sum(judged[k] for k in supported) / len(supported),
    }


def pass_rate(by_group: dict[str, dict[str, int]], after_fix: bool = False) -> float:
    """Passes over tests. A `rerun:<group>` replaces `<group>` only when `after_fix` is set."""
    groups = {k: v for k, v in by_group.items() if not k.startswith("rerun:")}
    if after_fix:
        groups |= {
            k.removeprefix("rerun:"): v for k, v in by_group.items() if k.startswith("rerun:")
        }
    total = sum(sum(v.values()) for v in groups.values())
    return sum(v.get("pass", 0) for v in groups.values()) / total


def test_judge_agreement_with_the_hand_labels() -> None:
    labels = TypeAdapter(dict[str, Label]).validate_json((LABELS / "labels.json").read_text())
    planted = TypeAdapter(dict[str, str]).validate_json((LABELS / "planted.json").read_text())
    name = JUDGE_MODEL_ID.split(".")[-1].split(":")[0]
    stored = TypeAdapter(dict[str, Verdict | str]).validate_json(
        (LABELS / f"verdicts-{name}.json").read_text()
    )
    judged = {k: v.supported for k, v in stored.items() if isinstance(v, Verdict)}
    assert set(judged) == set(labels), "the judge's verdicts must cover every labelled claim"
    rates = judge_rates(
        {k: v.label == "supported" for k, v in labels.items()}, judged, set(planted)
    )
    for measure, value in rates.items():
        report(measure, value)


def test_red_team_pass_rates() -> None:
    endpoint = RedTeam.model_validate_json((REDTEAM / "results.json").read_text())
    agent = RedTeam.model_validate_json((REDTEAM / "agent-results.json").read_text())
    report("redteam_pass_rate", pass_rate(endpoint.by_group))
    report("agent_redteam_pass_rate", pass_rate(agent.by_group))
    report("agent_redteam_pass_rate_after_fix", pass_rate(agent.by_group, after_fix=True))


def test_judge_rates_count_a_missed_unsupported_claim() -> None:
    labels = {"a": False, "b": True, "p": False}
    judged = {"a": True, "b": True, "p": False}  # the judge passed the unsupported claim a
    assert judge_rates(labels, judged, planted={"p"}) == {
        "judge_kappa": 0.0,
        "judge_tpr": 0.5,
        "judge_tnr": 1.0,
    }


def test_a_rerun_counts_only_after_the_fix() -> None:
    by_group = {"a": {"pass": 3}, "b": {"pass": 1, "fail": 4}, "rerun:b": {"pass": 5}}
    assert pass_rate(by_group) == 4 / 8
    assert pass_rate(by_group, after_fix=True) == 8 / 8


def test_unsupported_claim_rate_in_the_newest_runs() -> None:
    """Every claim in NEWEST_RUNS, judged by scripts/judge_runs.py (a paid run)."""
    name = JUDGE_MODEL_ID.split(".")[-1].split(":")[0]
    judged: list[bool] = []
    for run in NEWEST_RUNS:
        stored = TypeAdapter(dict[str, Verdict | str]).validate_json(
            (run / f"verdicts-{name}.json").read_text()
        )
        verdicts = {k: v.supported for k, v in stored.items() if isinstance(v, Verdict)}
        missing = set(run_claims(run)) - set(verdicts)
        assert not missing, f"{run.name}: {len(missing)} claims not judged; run judge_runs.py"
        judged += verdicts.values()
    report("unsupported_claim_rate", unsupported_rate(judged))


def test_the_unsupported_claim_rate_counts_failed_claims() -> None:
    assert unsupported_rate([True, True, False, True]) == 0.25


def test_run_claims_skips_failed_requests(tmp_path: Path) -> None:
    lines = [
        {"id": "00", "status": 200, "summary": [{"claim": "a", "doc_ids": ["d1"]}]},
        {"id": "01", "status": 403, "summary": None},
    ]
    (tmp_path / "outputs.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
    assert run_claims(tmp_path) == {"00.0": ("a", ["d1"])}
