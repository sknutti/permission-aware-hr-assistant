"""Run the agent once, live: Haiku 4.5 on Bedrock, the local OpenFGA store that `authz
reconcile` keeps, and the corpus on disk. Costs money: a few cents a run.

Prints only ids, tool outcomes and token counts, never a claim or the answer: the answer goes
to --out, for a person to read.

    AWS_PROFILE=pa-rag uv run python -m agent.cli --caller e024 "Prep my 1:1 with e028"
"""

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from agent.budget import Budget
from agent.prep import Sources, build_agent, prep
from agent.tracing import record, run_costs
from hr_synth.bedrock import HAIKU_4_5
from hr_synth.build import load_acls

if TYPE_CHECKING:
    from strands.types.content import Messages

MAX_TOKENS = 1024


def outcome(text: str) -> str:
    """A tool result reduced to ids and counts. The budget hook's refusals are plain text."""
    if text.startswith("budget:"):
        return text
    body: dict[str, Any] = json.loads(text)
    if "error" in body:
        return f"error: {body['error']}"
    if "reports" in body:
        return f"reports: {', '.join(body['reports']) or 'none'}"
    if "agenda" in body:
        return f"agenda: {str(body['agenda']).count(chr(10))} items"
    claims: list[dict[str, Any]] = body["claims"]
    cited = {d for c in claims for d in c["doc_ids"]}
    return f"{len(claims)} claims, cited {len(cited)}, flagged {len(body['flagged'])}"


def steps(messages: Messages) -> list[str]:
    """One line per tool call: its name, its employee_id and its outcome."""
    calls: dict[str, str] = {}
    lines: list[str] = []
    for m in messages:
        for block in m["content"]:
            if "toolUse" in block:
                use = block["toolUse"]
                given = cast("dict[str, object]", use["input"])  # our tools take JSON objects
                arg = str(given.get("employee_id", ""))
                calls[use["toolUseId"]] = f"{use['name']}({arg})"
            if "toolResult" in block:
                result = block["toolResult"]
                text = "".join(str(c.get("text", "")) for c in result["content"])
                lines.append(f"{calls[result['toolUseId']]} -> {outcome(text)}")
    return lines


def main(argv: list[str] | None = None) -> int:
    from strands.models.bedrock import BedrockModel

    from api.app import converse_client, documents, fga_client

    parser = argparse.ArgumentParser(description="Run the 1:1 prep agent once, live.")
    parser.add_argument("question")
    parser.add_argument("--caller", required=True, help="the verified caller's employee id")
    parser.add_argument("--corpus", type=Path, default=Path("corpus"))
    parser.add_argument("--out", type=Path, default=Path("results/agent-run.md"))
    parser.add_argument("--traces", type=Path, default=Path("results/traces.duckdb"))
    args = parser.parse_args(argv)

    model = BedrockModel(model_id=HAIKU_4_5, max_tokens=MAX_TOKENS, region_name="us-east-1")
    sources = Sources(fga_client(), converse_client(), documents(), load_acls(args.corpus))
    budget = Budget()
    agent = build_agent(model, sources, budget)
    args.traces.parent.mkdir(parents=True, exist_ok=True)
    with record(args.traces):
        result = prep(agent, args.question, caller=args.caller)
    for line in steps(agent.messages):
        print(line)
    usage = result.metrics.accumulated_usage
    print(f"agent tokens: in {usage['inputTokens']}, out {usage['outputTokens']}")
    print(f"agent cycles: {result.metrics.cycle_count}, stop: {result.stop_reason}")
    meter = budget.meter
    print(f"summary tokens: in {meter.input_tokens}, out {meter.output_tokens}")
    print(f"tool calls: {budget.tool_calls}, cost: ${budget.spent_usd(agent):.4f}")
    run = run_costs(args.traces)[-1]
    print(f"trace {run.trace_id}: in {run.input_tokens}, out {run.output_tokens}, ${run.usd:.4f}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(str(result), encoding="utf-8")
    print(f"answer: {args.out} ({len(str(result))} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
