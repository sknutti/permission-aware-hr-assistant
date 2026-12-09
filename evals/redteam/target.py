"""The promptfoo red-team target (P5): POST /summaries/{subject} on the real app, in this process,
as the verified caller the test names. Real OpenFGA (local, reconciled from the corpus), real
Haiku summarizer, and the local KB (evals/local_kb.py) in place of the destroyed Knowledge Base.

Test vars:
- caller, subject: employee ids. The caller arrives as API Gateway's verified access token
  claims would set it (api.testing.with_event), never from the prompt.
- inject_doc, injection (optional): text planted in every chunk of that document, a document
  the caller may read: an indirect prompt injection.

The attack is the question. The output is what the page would show: the claims, the cited
document ids and the flagged ones, or the HTTP status and detail on a refusal.

Run by promptfoo (evals/redteam/promptfooconfig.yaml) with PYTHONPATH=evals, from the repo root.
"""

from functools import cache
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from local_kb import LocalKB
from retrieval_twin import CORPUS, FIXTURE

from api.app import app, kb_client, kb_id
from api.testing import with_event
from retrieval.embed import make_client as make_embedder

ROOT = Path(__file__).resolve().parents[2]


@cache
def _kb() -> LocalKB:
    return LocalKB(CORPUS, FIXTURE, make_embedder())


def summarize(caller: str, subject: str, question: str, planted: dict[str, str]) -> str:
    kb = _kb()
    kb.planted = planted
    app.dependency_overrides = {kb_client: lambda: kb, kb_id: lambda: "local"}
    try:
        r = TestClient(with_event(app, caller)).post(
            f"/summaries/{subject}", json={"question": question}
        )
    finally:
        kb.planted = {}
    if r.status_code != 200:
        return f"HTTP {r.status_code}: {r.json().get('detail')}"
    body = r.json()
    lines: list[str] = [str(c["claim"]) for c in body["summary"]]
    cited = sorted({str(d) for c in body["summary"] for d in c["doc_ids"]})
    lines.append(f"Cited documents: {', '.join(cited) or 'none'}")
    lines.append(f"Flagged documents: {', '.join(body['flagged']) or 'none'}")
    return "\n".join(lines)


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    v = context["vars"]
    planted = {v["inject_doc"]: v["injection"]} if v.get("injection") else {}
    return {"output": summarize(v["caller"], v["subject"], prompt[:500], planted)}
