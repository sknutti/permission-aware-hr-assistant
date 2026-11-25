"""Titan Text Embeddings v2 (1024 dims, normalized), with a local cache keyed by the text's hash.

The cache is a LanceDB table beside the indexes (.lancedb/, not committed): rebuilding an index
or re-running an eval embeds nothing twice. Every text costs a call, since Titan's
InvokeModel takes one text at a time.
"""

import hashlib
import json
from array import array
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol, cast

import boto3
import pyarrow as pa
from botocore.config import Config

from retrieval.lance import append, create_table, has_table

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lancedb.db import DBConnection

TITAN_V2 = "amazon.titan-embed-text-v2:0"
DIMENSIONS = 1024
WORKERS = 8
CACHE_TABLE = "embedding_cache"
CACHE_SCHEMA = pa.schema([("key", pa.string()), ("vector", pa.list_(pa.float32(), DIMENSIONS))])

type Vector = list[float]


class InvokeClient(Protocol):
    """The one call we make: BedrockRuntimeClient.invoke_model, or a test fake."""

    def invoke_model(self, *, modelId: str, body: str) -> dict[str, Any]: ...


def make_client() -> InvokeClient:
    config = Config(
        max_pool_connections=WORKERS,
        retries={"mode": "adaptive", "total_max_attempts": 8},
    )
    return cast("InvokeClient", boto3.client("bedrock-runtime", config=config))


def cache_key(text: str) -> str:
    return hashlib.sha256(f"{TITAN_V2}:{DIMENSIONS}:{text}".encode()).hexdigest()


def embed_one(client: InvokeClient, text: str) -> Vector:
    body = json.dumps({"inputText": text, "dimensions": DIMENSIONS, "normalize": True})
    response = client.invoke_model(modelId=TITAN_V2, body=body)
    payload = json.loads(response["body"].read())
    # Rounded to float32, as LanceDB stores it, so a text's vector is the same fresh or cached.
    vector = list(array("f", payload["embedding"]))
    if len(vector) != DIMENSIONS:
        raise ValueError(f"expected {DIMENSIONS} dims, got {len(vector)}")
    return vector


def _load_cache(db: DBConnection) -> dict[str, Vector]:
    if not has_table(db, CACHE_TABLE):
        return {}
    rows = db.open_table(CACHE_TABLE).to_arrow().to_pylist()
    return {str(r["key"]): [float(x) for x in r["vector"]] for r in rows}


def embed(
    db: DBConnection, texts: Sequence[str], client: InvokeClient | None = None
) -> list[Vector]:
    """Vectors for texts, in order. Only texts missing from the cache are sent to Bedrock."""
    cache = _load_cache(db)
    missing = sorted({t for t in texts if cache_key(t) not in cache})
    if missing:
        client = client or make_client()
        with ThreadPoolExecutor(WORKERS) as pool:
            vectors = list(pool.map(partial(embed_one, client), missing))
        new = dict(zip(map(cache_key, missing), vectors, strict=True))
        data = pa.Table.from_pylist(
            [{"key": k, "vector": v} for k, v in new.items()], schema=CACHE_SCHEMA
        )
        if has_table(db, CACHE_TABLE):
            append(db.open_table(CACHE_TABLE), data)
        else:
            create_table(db, CACHE_TABLE, data)
        cache.update(new)
    return [cache[cache_key(t)] for t in texts]
