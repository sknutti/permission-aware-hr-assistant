"""bedrock-agent-runtime's retrieve, offline: the red team's stand-in for the destroyed Knowledge
Base (P5). It searches the contextual chunks by their committed Titan v2 vectors
(fixtures/embeddings.npz), applies the RetrievalFilter with retrieval.kb.matches, the oracle the
live probe checked AWS against, and returns what the KB returns: the chunk's search text and its
sidecar metadata. So /summaries runs its real filter, after-check and summarizer over it.

A question without a vector is embedded with Titan v2 (one Bedrock call). `planted` adds text to
every chunk of a document: an indirect injection in a document the caller may read."""

from typing import TYPE_CHECKING, Any

import numpy as np

from retrieval.chunking import chunk_corpus, load_corpus
from retrieval.contextual import load_contexts
from retrieval.embed import cache_key, embed_one
from retrieval.kb import matches, sidecar

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from numpy.typing import NDArray

    from retrieval.embed import InvokeClient


class LocalKB:
    def __init__(
        self,
        corpus: Path,
        fixture: Path,
        embedder: InvokeClient,
        planted: Mapping[str, str] | None = None,
    ) -> None:
        chunks = chunk_corpus(
            load_corpus(corpus), "contextual", load_contexts(corpus / "contexts.json")
        )
        with np.load(fixture) as data:
            index = {str(k): i for i, k in enumerate(data["keys"])}
            vectors = data["vectors"].astype(np.float32)
        self._vectors: dict[str, NDArray[np.float32]] = {k: vectors[i] for k, i in index.items()}
        self._metadata = [sidecar(c)["metadataAttributes"] for c in chunks]
        self._texts = [c.search_text for c in chunks]
        self._matrix = np.stack([self._vectors[cache_key(t)] for t in self._texts])
        self._embedder = embedder
        self.planted = dict(planted or {})
        self.queries: list[str] = []

    def _vector(self, text: str) -> NDArray[np.float32]:
        known = self._vectors.get(cache_key(text))
        if known is not None:
            return known
        return np.asarray(embed_one(self._embedder, text), dtype=np.float32)

    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]:
        query = str(retrievalQuery["text"])
        self.queries.append(query)
        search = retrievalConfiguration["vectorSearchConfiguration"]
        f = search.get("filter")
        keep = [i for i, m in enumerate(self._metadata) if f is None or matches(f, m)]
        if not keep:
            return {"retrievalResults": []}
        scores = self._matrix[keep] @ self._vector(query)
        order = np.argsort(-scores, kind="stable")[: int(search["numberOfResults"])]
        results: list[dict[str, Any]] = []
        for j in order:
            i = keep[int(j)]
            meta = self._metadata[i]
            text = self._texts[i]
            extra = self.planted.get(meta["doc_id"])
            if extra is not None:
                text = f"{text}\n{extra}"
            results.append(
                {"score": float(scores[j]), "content": {"text": text}, "metadata": dict(meta)}
            )
        return {"retrievalResults": results}
