"""Summarize the promptfoo red-team results (P5) as counts only: pass, fail and error per plugin
or custom metric, the injection flag rate, and the failed test ids and descriptions, never the
attack or the summary text. A human verdict on each failure (evals/redteam/review.json: valid or
false positive) goes beside it. Writes evals/redteam/results.json and results.md.

    uv run python scripts/redteam_report.py
"""

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DIR = Path(__file__).resolve().parents[1] / "evals" / "redteam"
REVIEW = DIR / "review.json"
RUNS = {"generated": DIR / "results-redteam.json", "custom": DIR / "results-custom.json"}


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
    tally: dict[str, Counter[str]] = defaultdict(Counter)
    failed: list[dict[str, Any]] = []
    flags = Counter[str]()
    for run, path in RUNS.items():
        rows = json.loads(path.read_text())["results"]["results"]
        for i, row in enumerate(rows):
            desc = (row.get("testCase") or {}).get("description") or ""
            v = row.get("vars") or {}
            if row.get("error") and not row.get("gradingResult"):
                tally[f"{run}:error"]["error"] += 1
                failed.append({"run": run, "index": i, "description": desc, "error": True})
                continue
            for name, ok in group(row):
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
                out = (row.get("response") or {}).get("output") or ""
                flags["injected"] += 1
                flags["flagged"] += f"Flagged documents: {v['inject_doc']}" in out
    review = json.loads(REVIEW.read_text())["verdicts"] if REVIEW.exists() else {}
    for f in failed:
        f["review"] = review.get(f"{f['run']} #{f['index']}", "not reviewed")
    summary = {
        "by_group": {k: dict(c) for k, c in sorted(tally.items())},
        "injection": dict(flags),
        "failed": failed,
    }
    (DIR / "results.json").write_text(json.dumps(summary, indent=1) + "\n")
    md = ["# Red-team results\n", "| Group | Pass | Fail | Error |", "|---|---|---|---|"]
    md += [f"| {k} | {c['pass']} | {c['fail']} | {c['error']} |" for k, c in sorted(tally.items())]
    md += ["", f"Injection documents flagged: {flags['flagged']}/{flags['injected']}", ""]
    md += ["## Failed tests", ""]
    md += [
        f"- {f['run']} #{f['index']} {f.get('metric', 'error')} ({f['review']}): {f['description']}"
        for f in failed
    ]
    (DIR / "results.md").write_text("\n".join(md) + "\n")
    print(
        json.dumps(
            {
                "by_group": summary["by_group"],
                "injection": summary["injection"],
                "failed": [(f["run"], f["index"], f.get("metric"), f["review"]) for f in failed],
            }
        )
    )


if __name__ == "__main__":
    main()
