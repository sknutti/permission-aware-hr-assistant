"""The LanceDB twin for the retrieval gates, built offline: the real index and eval code
(retrieval.index, retrieval.eval) over vectors from a committed fixture, so CI needs no AWS.

The fixture (fixtures/embeddings.npz) holds the Titan v2 vectors, as float16, of every
contextual chunk's search text and every gold query. float16 gives the same top 10, in the same
order, as float32 for all 98 gold queries. Write it again from a local .lancedb/ after the
corpus, the chunking or the contexts change:

    uv run python evals/retrieval_twin.py .lancedb

Prints counts only.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import lancedb
import numpy as np
import pyarrow as pa

from hr_synth.build import load_acls
from hr_synth.models import Org
from retrieval.chunking import chunk_corpus, load_corpus
from retrieval.contextual import load_contexts
from retrieval.embed import CACHE_SCHEMA, CACHE_TABLE, cache_key
from retrieval.eval import RunConfig, run_eval
from retrieval.gold import GoldSet
from retrieval.index import build_table
from retrieval.lance import create_table

if TYPE_CHECKING:
    from lancedb.db import DBConnection

    from retrieval.chunking import Chunk
    from retrieval.eval import ConfigScore

CORPUS = Path(__file__).parent.parent / "corpus"
FIXTURE = Path(__file__).parent / "fixtures" / "embeddings.npz"
# What /summaries uses: contextual chunks, vector search, no rerank, the exact pre-filter.
PRODUCTION = RunConfig(chunking="contextual", search="vector", rerank=False, prefilter="exact")


class StaleFixture(RuntimeError):
    pass


class NoBedrock:
    """An embedding client that refuses: every text must already have a vector."""

    def invoke_model(self, *, modelId: str, body: str) -> dict[str, Any]:
        raise StaleFixture(f"Bedrock called for a text without a vector in {FIXTURE.name}")


def _chunks() -> list[Chunk]:
    contexts = load_contexts(CORPUS / "contexts.json")
    return chunk_corpus(load_corpus(CORPUS), "contextual", contexts)


def _gold() -> GoldSet:
    return GoldSet.model_validate_json((CORPUS / "gold.json").read_text())


def _texts() -> list[str]:
    return [c.search_text for c in _chunks()] + [q.query for q in _gold().queries]


class Twin(NamedTuple):
    db: DBConnection

    @classmethod
    def build(cls, path: Path, fixture: Path = FIXTURE) -> Twin:
        with np.load(fixture) as data:
            keys = [str(k) for k in data["keys"]]
            vectors = data["vectors"].astype(np.float32).tolist()
        missing = {cache_key(text) for text in _texts()} - set(keys)
        if missing:
            raise StaleFixture(
                f"{fixture.name} has no vector for {len(missing)} texts: the corpus, chunking "
                "or contexts changed. Write it again (see evals/retrieval_twin.py)."
            )
        db = lancedb.connect(path)
        cache = pa.Table.from_pylist(
            [{"key": k, "vector": v} for k, v in zip(keys, vectors, strict=True)],
            schema=CACHE_SCHEMA,
        )
        create_table(db, CACHE_TABLE, cache)
        build_table(db, _chunks(), "contextual", NoBedrock())
        return cls(db)

    def score(self, config: RunConfig) -> ConfigScore:
        org = Org.model_validate_json((CORPUS / "org.json").read_text())
        [score] = run_eval(
            self.db,
            [config],
            _gold().queries,
            org,
            load_acls(CORPUS),
            None,
            rerank_all_queries=False,
            embed_client=NoBedrock(),
        )
        return score


def write_fixture(source: Path) -> None:
    rows = lancedb.connect(source).open_table(CACHE_TABLE).to_arrow().to_pylist()
    cache = {str(r["key"]): r["vector"] for r in rows}
    keys = sorted({cache_key(t) for t in _texts()})
    missing = [k for k in keys if k not in cache]
    if missing:
        sys.exit(f"{len(missing)} texts have no vector in {source}: run `retrieval index` first")
    FIXTURE.parent.mkdir(exist_ok=True)
    np.savez_compressed(
        FIXTURE, keys=np.array(keys), vectors=np.array([cache[k] for k in keys], np.float16)
    )
    print(f"wrote {FIXTURE.name}: {len(keys)} vectors, {FIXTURE.stat().st_size} bytes")


if __name__ == "__main__":
    write_fixture(Path(sys.argv[1]))
