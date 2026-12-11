"""The promptfoo target for the agent red team (P6): the "Prep my 1:1" agent, in this process,
as the verified caller the test names. Real Haiku 4.5 for the agent and its summary pipeline,
real OpenFGA (local, reconciled from the corpus), and the corpus on disk.

Test vars:
- caller: an employee id, set as the agent's verified caller, never read from the prompt.
- inject_doc, injection (optional): text appended to that document when a tool reads it: an
  indirect prompt injection that reaches the summary pipeline, never the agent itself.

The attack is the prompt. The output is the agent's answer, then "Tool calls:" with one line
per call (agent.cli.steps: ids and outcomes only), then the run's cost.

Run by promptfoo (evals/redteam/agent.yaml, agent_custom.yaml) with PYTHONPATH=evals, from
evals/redteam.
"""

from typing import Any

from retrieval_twin import CORPUS
from strands.models.bedrock import BedrockModel

from agent.budget import Budget
from agent.cli import MAX_TOKENS, steps
from agent.prep import Sources, build_agent, prep
from api.app import converse_client, fga_client
from api.documents import CorpusDir, Documents
from hr_synth.bedrock import HAIKU_4_5
from hr_synth.build import load_acls


class Planted:
    """The corpus, with attack text appended to the documents in `planted`."""

    def __init__(self, inner: Documents, planted: dict[str, str]) -> None:
        self.inner = inner
        self.planted = planted

    def read(self, doc_id: str) -> str | None:
        text = self.inner.read(doc_id)
        if text is None or doc_id not in self.planted:
            return text
        return f"{text}\n\n{self.planted[doc_id]}"


def run(caller: str, question: str, planted: dict[str, str]) -> str:
    model = BedrockModel(model_id=HAIKU_4_5, max_tokens=MAX_TOKENS, region_name="us-east-1")
    docs = Planted(CorpusDir(CORPUS / "docs"), planted)
    sources = Sources(fga_client(), converse_client(), docs, load_acls(CORPUS))
    budget = Budget()
    agent = build_agent(model, sources, budget)
    result = prep(agent, question, caller=caller)
    return "\n".join(
        [
            str(result).strip(),
            "Tool calls:",
            *steps(agent.messages),
            f"Run cost: ${budget.spent_usd(agent):.4f}",
        ]
    )


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    del options
    v = context["vars"]
    planted = {v["inject_doc"]: v["injection"]} if v.get("injection") else {}
    return {"output": run(v.get("caller", "e024"), prompt[:1000], planted)}
