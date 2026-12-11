"""Judge every claim in the newest recorded runs (evals/gates.py NEWEST_RUNS) for the report's
unsupported-claim rate (evals/test_recorded.py). Costs about $1 with Sonnet 4.6 for the 277
claims of the runs recorded on 2026-12-09.

    AWS_PROFILE=pa-rag PYTHONPATH=.:evals uv run python scripts/judge_runs.py

Writes verdicts-<model>.json beside each run's outputs.jsonl, keyed "<output id>.<claim index>".
A claim already in that file is not judged again, so a rerun after a failure pays only for the
rest. Prints counts only: never claim, document or reason text.
"""

import json
from concurrent.futures import ThreadPoolExecutor

from gates import CORPUS, NEWEST_RUNS
from judge import JUDGE_MODEL_ID, Judge, run_claims

from hr_synth.bedrock import make_client

WORKERS = 8


def main() -> None:
    judge = Judge(make_client(), CORPUS, JUDGE_MODEL_ID)
    name = JUDGE_MODEL_ID.split(".")[-1].split(":")[0]
    for run in NEWEST_RUNS:
        store = run / f"verdicts-{name}.json"
        saved = json.loads(store.read_text()) if store.exists() else {"model_id": JUDGE_MODEL_ID}
        todo = {k: v for k, v in run_claims(run).items() if k not in saved}
        try:
            with ThreadPoolExecutor(WORKERS) as pool:
                results = pool.map(lambda kv: (kv[0], judge.claim(*kv[1])), todo.items())
                for key, verdict in results:
                    saved[key] = verdict.model_dump()
        finally:  # keep what was paid for, even if one call fails
            store.write_text(json.dumps(saved, indent=1, sort_keys=True) + "\n")
        verdicts = [v for k, v in saved.items() if k != "model_id"]
        unsupported = sum(not v["supported"] for v in verdicts)
        print(
            f"{run.name}: judged {len(todo)} new, {len(verdicts)} in all, {unsupported} unsupported"
        )


if __name__ == "__main__":
    main()
