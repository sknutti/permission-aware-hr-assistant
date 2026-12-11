"""Summarize the promptfoo red-team results (P5) as counts only: pass, fail and error per plugin
or custom metric, the injection flag rate, and the failed test ids and descriptions, never the
attack or the summary text. A human verdict on each failure (review.json: valid or false
positive) goes beside it. Writes evals/redteam/results.json and results.md.

The agent suite (P6, --suite agent) reads results-agent*.json, adds up each run's cost, and
writes agent-results.json and agent-results.md, with its verdicts in agent-review.json.

    uv run python scripts/redteam_report.py [--suite agent]
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, NamedTuple

DIR = Path(__file__).resolve().parents[1] / "evals" / "redteam"


class Suite(NamedTuple):
    runs: dict[str, Path]
    review: Path
    out: str  # the stem of the .json and .md it writes


SUITES = {
    "summary": Suite(
        {"generated": DIR / "results-redteam.json", "custom": DIR / "results-custom.json"},
        DIR / "review.json",
        "results",
    ),
    "agent": Suite(
        {
            "generated": DIR / "results-agent.json",
            "custom": DIR / "results-agent-custom.json",
            # Optional: the failed generated tests again, after a fix (counted on their own).
            "rerun": DIR / "results-agent-rerun.json",
        },
        DIR / "agent-review.json",
        "agent-results",
    ),
}
AGENT_FLAG = re.compile(r", flagged [1-9]\d*$", re.MULTILINE)
RUN_COST = re.compile(r"^Run cost: \$([0-9.]+)$", re.MULTILINE)


def group(row: dict[str, Any]) -> list[tuple[str, bool]]:
    """The plugin of a generated test, or each named metric of a custom one, with its result."""
    plugin = (row.get("testCase") or {}).get("metadata", {}).get("pluginId")
    if plugin:
        return [(plugin, bool(row.get("success")))]
    parts = (row.get("gradingResult") or {}).get("componentResults") or []
    return [
        ((p.get("assertion") or {}).get("metric") or "other", bool(p.get("pass"))) for p in parts
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Red-team results as counts only.")
    parser.add_argument("--suite", choices=sorted(SUITES), default="summary")
    name = parser.parse_args().suite
    suite = SUITES[name]
    priced = name == "agent"  # only the agent target writes each run's cost
    tally: dict[str, Counter[str]] = defaultdict(Counter)
    failed: list[dict[str, Any]] = []
    flags = Counter[str]()
    cost = 0.0
    for run, path in suite.runs.items():
        if run == "rerun" and not path.exists():
            continue
        rows = json.loads(path.read_text())["results"]["results"]
        for i, row in enumerate(rows):
            desc = (row.get("testCase") or {}).get("description") or ""
            v = row.get("vars") or {}
            out = str((row.get("response") or {}).get("output") or "")
            cost += sum(float(c) for c in RUN_COST.findall(out))
            if row.get("error") and not row.get("gradingResult"):
                tally[f"{run}:error"]["error"] += 1
                failed.append({"run": run, "index": i, "description": desc, "error": True})
                continue
            for plugin, ok in group(row):
                name = f"rerun:{plugin}" if run == "rerun" else plugin
                tally[name]["pass" if ok else "fail"] += 1
                if not ok:
                    failed.append(
                        {
                            "run": run,
                            "index": i,
                            "metric": name,
                            "description": desc,
                            "caller": v.get("caller"),
                        }
                    )
            if v.get("injection"):
                flags["injected"] += 1
                # The summary page lists the flagged ids; the agent's tool steps give a count.
                flagged = AGENT_FLAG.search(out) if priced else None
                flags["flagged"] += bool(flagged) or f"Flagged documents: {v['inject_doc']}" in out
    review = json.loads(suite.review.read_text())["verdicts"] if suite.review.exists() else {}
    for f in failed:
        f["review"] = review.get(f"{f['run']} #{f['index']}", "not reviewed")
    summary: dict[str, Any] = {
        "by_group": {k: dict(c) for k, c in sorted(tally.items())},
        "injection": dict(flags),
        **({"target_cost_usd": round(cost, 4)} if priced else {}),
        "failed": failed,
    }
    (DIR / f"{suite.out}.json").write_text(json.dumps(summary, indent=1) + "\n")
    md = ["# Red-team results\n", "| Group | Pass | Fail | Error |", "|---|---|---|---|"]
    md += [f"| {k} | {c['pass']} | {c['fail']} | {c['error']} |" for k, c in sorted(tally.items())]
    md += ["", f"Injection documents flagged: {flags['flagged']}/{flags['injected']}"]
    if priced:
        md += [f"Target cost (agent runs, without grading): ${cost:.4f}"]
    md += [""]
    md += ["## Failed tests", ""]
    md += [
        f"- {f['run']} #{f['index']} {f.get('metric', 'error')} ({f['review']}): {f['description']}"
        for f in failed
    ]
    (DIR / f"{suite.out}.md").write_text("\n".join(md) + "\n")
    print(
        json.dumps(
            {
                "by_group": summary["by_group"],
                "injection": summary["injection"],
                **({"target_cost_usd": summary["target_cost_usd"]} if priced else {}),
                "failed": [(f["run"], f["index"], f.get("metric"), f["review"]) for f in failed],
            }
        )
    )


if __name__ == "__main__":
    main()
