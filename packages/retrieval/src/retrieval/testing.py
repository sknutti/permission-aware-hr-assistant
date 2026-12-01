"""Test doubles for Bedrock embeddings, rerank and KB Retrieve. Imported by tests; never by
production code."""

import hashlib
import io
import json
import math
from typing import TYPE_CHECKING, Any

from hr_synth.models import Employee, Org, Role, Team
from retrieval.embed import DIMENSIONS, TITAN_V2
from retrieval.kb import matches

if TYPE_CHECKING:
    from collections.abc import Mapping


class FakeTitan:
    """Deterministic unit vectors from the text's hash; records every text it was sent."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def invoke_model(self, *, modelId: str, body: str) -> dict[str, Any]:
        assert modelId == TITAN_V2
        request = json.loads(body)
        assert request["dimensions"] == DIMENSIONS
        assert request["normalize"] is True
        text = request["inputText"]
        self.texts.append(text)
        seed = hashlib.sha256(text.encode()).digest()
        raw = [seed[i % len(seed)] - 127.5 for i in range(DIMENSIONS)]
        norm = math.sqrt(sum(x * x for x in raw))
        payload = {"embedding": [x / norm for x in raw], "inputTextTokenCount": 1}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


class FakeReranker:
    """Satisfies rerank.RerankClient: scores each text by how many query words it contains."""

    def __init__(self) -> None:
        self.calls = 0

    def rerank(
        self,
        *,
        queries: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        rerankingConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls += 1
        words = set(queries[0]["textQuery"]["text"].lower().split())
        texts = [s["inlineDocumentSource"]["textDocument"]["text"].lower() for s in sources]
        assert rerankingConfiguration["type"] == "BEDROCK_RERANKING_MODEL"
        return {
            "results": [
                {"index": i, "relevanceScore": float(len(words & set(t.split())))}
                for i, t in enumerate(texts)
            ]
        }


class FakeKB:
    """Applies filters with kb.matches, except the operators in `ignores`, which it drops the way
    an unsupported operator may be dropped. `texts` maps chunk_id to the text it returns."""

    def __init__(
        self,
        rows: list[dict[str, str]],
        ignores: frozenset[str] = frozenset(),
        texts: Mapping[str, str] | None = None,
    ) -> None:
        self.rows = rows
        self.ignores = ignores
        self.texts = texts or {}
        self.calls = 0

    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls += 1
        search = retrievalConfiguration["vectorSearchConfiguration"]
        f = search.get("filter")
        keep = [r for r in self.rows if f is None or next(iter(f)) in self.ignores or matches(f, r)]
        hits = keep[: search["numberOfResults"]]
        return {
            "retrievalResults": [
                {
                    "score": 1.0,
                    "content": {"text": self.texts.get(r["chunk_id"], "")},
                    "metadata": {**r, "x-amz-bedrock-kb-chunk-id": "x"},
                }
                for r in hits
            ]
        }


# A tiny world: m1 manages i1 and i2; h1 is their HR partner.
def _emp(emp_id: str, role: Role, reports_to: str | None, hr: str | None) -> Employee:
    return Employee(
        id=emp_id,
        name=emp_id.upper(),
        email=f"{emp_id}@example.com",
        title=role,
        role=role,
        team_id=None if role == "hr_partner" else "t1",
        reports_to=reports_to,
        hr_partner_id=hr,
        peer_group="hr" if role == "hr_partner" else "team-t1",
    )


TINY_ORG = Org(
    seed=0,
    teams=(Team(id="t1", name="T1", manager_id="m1", director_id="m1"),),
    employees=(
        _emp("h1", "hr_partner", None, None),
        _emp("m1", "manager", None, "h1"),
        _emp("i1", "ic", "m1", "h1"),
        _emp("i2", "ic", "m1", "h1"),
    ),
)


class LeakyKB:
    """The worst KB: ignores the filter and the result cap and returns every chunk, best
    score first in row order. Whatever reaches the caller got there past the after-check."""

    def __init__(self, rows: list[dict[str, str]], texts: Mapping[str, str]) -> None:
        self.rows = rows
        self.texts = texts

    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "retrievalResults": [
                {
                    "score": 1.0 - i / len(self.rows),
                    "content": {"text": self.texts[r["chunk_id"]]},
                    "metadata": r,
                }
                for i, r in enumerate(self.rows)
            ]
        }
