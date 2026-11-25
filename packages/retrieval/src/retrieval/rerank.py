"""Cohere Rerank 3.5 through the Bedrock Rerank API, with an on-disk cache.

$2 per 1,000 queries, a query being up to 100 documents, so one call per eval query. The cache
(keyed by the query and the candidate texts) means re-running an eval never pays twice.
"""

import hashlib
import json
from typing import TYPE_CHECKING, Any, Protocol, cast

import boto3
from botocore.config import Config
from pydantic import TypeAdapter

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

COHERE_RERANK_3_5 = "arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"
MAX_SOURCES = 100  # one billed query; more would count as several
_CACHE = TypeAdapter(dict[str, list[int]])


class RerankClient(Protocol):
    """bedrock-agent-runtime's rerank call, or a test fake."""

    def rerank(
        self,
        *,
        queries: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        rerankingConfiguration: dict[str, Any],
    ) -> dict[str, Any]: ...


def make_client() -> RerankClient:
    config = Config(retries={"mode": "adaptive", "total_max_attempts": 8})
    return cast("RerankClient", boto3.client("bedrock-agent-runtime", config=config))


def _call(client: RerankClient, query: str, texts: Sequence[str]) -> dict[str, Any]:
    return client.rerank(
        queries=[{"type": "TEXT", "textQuery": {"text": query}}],
        sources=[
            {
                "type": "INLINE",
                "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": t}},
            }
            for t in texts
        ],
        rerankingConfiguration={
            "type": "BEDROCK_RERANKING_MODEL",
            "bedrockRerankingConfiguration": {
                "numberOfResults": len(texts),
                "modelConfiguration": {"modelArn": COHERE_RERANK_3_5},
            },
        },
    )


class Reranker:
    """Orders candidate texts by relevance. Returns their indices, best first."""

    def __init__(self, cache_path: Path, client: RerankClient | None = None) -> None:
        self._path = cache_path
        self._cache = _CACHE.validate_json(cache_path.read_text()) if cache_path.exists() else {}
        self._client = client
        self.calls = 0  # billed calls this session

    def order(self, query: str, texts: Sequence[str]) -> list[int]:
        if not texts:
            return []
        if len(texts) > MAX_SOURCES:
            raise ValueError(f"{len(texts)} candidates; at most {MAX_SOURCES} per billed query")
        key = hashlib.sha256(json.dumps([query, list(texts)]).encode()).hexdigest()
        if key not in self._cache:
            self._client = self._client or make_client()
            response = _call(self._client, query, texts)
            self.calls += 1
            ranked = sorted(response["results"], key=lambda r: -float(r["relevanceScore"]))
            order = [int(r["index"]) for r in ranked]
            if sorted(order) != list(range(len(texts))):
                raise ValueError("rerank did not return every candidate exactly once")
            self._cache[key] = order
        return self._cache[key]

    def save(self) -> None:
        self._path.write_text(json.dumps(self._cache, sort_keys=True) + "\n")
