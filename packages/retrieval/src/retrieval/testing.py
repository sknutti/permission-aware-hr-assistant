"""Test doubles for Bedrock embeddings and rerank. Imported by tests; never by production code."""

import hashlib
import io
import json
import math
from typing import Any

from retrieval.embed import DIMENSIONS, TITAN_V2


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
