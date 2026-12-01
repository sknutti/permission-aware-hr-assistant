"""The Bedrock Knowledge Base side: chunk files for its S3 data source, and Retrieve with the
same pre-filters the twin uses.

The data source runs with chunking NONE, so each file is one chunk and the KB embeds exactly what
the twin embedded (search_text: the context, then the sentence). Layout:

    <out>/<doc_id>/<nn>.txt                  the chunk's search_text
    <out>/<doc_id>/<nn>.txt.metadata.json    {"metadataAttributes": {chunk_id, doc_id, ACL...}}

Plain-string attributes are filterable and are not prepended to the embedded text. A KB on S3
Vectors allows 1 KB of custom metadata and 35 keys per vector; ours is about 200 bytes.
"""

import json
import shutil
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

import boto3
from botocore.config import Config

from hr_synth.models import Frozen
from retrieval.filters import exact_clauses
from retrieval.index import ACL_FIELDS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    from retrieval.chunking import Chunk
    from retrieval.filters import AccessScope, Clause

METADATA_LIMIT = 1024  # bytes of custom metadata per vector, KB on S3 Vectors
MARKER = ".kb-export"  # only a directory holding this is cleared before a fresh export


def sidecar(chunk: Chunk) -> dict[str, dict[str, str]]:
    attrs = {"chunk_id": chunk.chunk_id, "doc_id": chunk.doc_id}
    attrs |= {field: getattr(chunk.acl, field) for field in ACL_FIELDS}
    return {"metadataAttributes": attrs}


def chunk_path(out: Path, chunk: Chunk) -> Path:
    doc_id, n = chunk.chunk_id.split("#")
    return out / doc_id / f"{n}.txt"


def export_chunks(chunks: list[Chunk], out: Path) -> int:
    """Write one file and one sidecar per chunk. A previous export in `out` is replaced, so
    `aws s3 sync --delete` then removes chunks that no longer exist."""
    if out.exists():
        if not (out / MARKER).exists():
            raise FileExistsError(f"{out} exists and is not a KB export; pick another --out")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).touch()
    for chunk in chunks:
        meta = sidecar(chunk)
        if len(json.dumps(meta["metadataAttributes"]).encode()) >= METADATA_LIMIT:
            raise ValueError(f"{chunk.chunk_id}: metadata over the KB's 1 KB limit")
        path = chunk_path(out, chunk)
        path.parent.mkdir(exist_ok=True)
        path.write_text(chunk.search_text)
        path.with_name(path.name + ".metadata.json").write_text(json.dumps(meta, indent=2))
    return len(chunks)


# --- Retrieve and its metadata filters ------------------------------------------------------

type Filter = dict[str, Any]  # a Bedrock RetrievalFilter
type SearchType = Literal["SEMANTIC", "HYBRID"]
MAX_RESULTS = 100  # Retrieve's numberOfResults ceiling


def equals(key: str, value: str) -> Filter:
    return {"equals": {"key": key, "value": value}}


def in_(key: str, values: Iterable[str]) -> Filter:
    return {"in": {"key": key, "value": sorted(values)}}


def and_all(*filters: Filter) -> Filter:
    return {"andAll": list(filters)}


def or_all(*filters: Filter) -> Filter:
    return {"orAll": list(filters)}


def _one_of(key: str, values: Sequence[str]) -> Filter:
    return equals(key, values[0]) if len(values) == 1 else in_(key, values)


def clause_filter(clause: Clause) -> Filter:
    field = _one_of(clause.field, clause.values)
    if clause.visibilities is None:
        return field
    return and_all(field, _one_of("visibility", clause.visibilities))


def exact_filter(scope: AccessScope) -> Filter:
    """The exact pre-filter as a RetrievalFilter: an orAll of at most 5 clauses, each one an
    equals/in or an andAll of two (one level of nesting, as the KB allows)."""
    clauses = [clause_filter(c) for c in exact_clauses(scope)]
    return clauses[0] if len(clauses) == 1 else or_all(*clauses)


def matches(f: Filter, metadata: Mapping[str, str]) -> bool:
    """What a RetrievalFilter selects, for the operators this lab uses. A test oracle for
    exact_filter; the live probe checks AWS applies the same meaning."""
    ((op, arg),) = f.items()
    match op:
        case "equals":
            return metadata.get(arg["key"]) == arg["value"]
        case "notEquals":
            return metadata.get(arg["key"]) != arg["value"]
        case "in":
            return metadata.get(arg["key"]) in arg["value"]
        case "notIn":
            return metadata.get(arg["key"]) not in arg["value"]
        case "startsWith":
            return str(metadata.get(arg["key"], "")).startswith(arg["value"])
        case "stringContains":
            return arg["value"] in str(metadata.get(arg["key"], ""))
        case "andAll":
            return all(matches(g, metadata) for g in arg)
        case "orAll":
            return any(matches(g, metadata) for g in arg)
        case _:
            raise ValueError(f"unknown filter operator {op}")


class RetrieveClient(Protocol):
    """bedrock-agent-runtime's retrieve call, or a test fake."""

    def retrieve(
        self,
        *,
        knowledgeBaseId: str,
        retrievalQuery: dict[str, Any],
        retrievalConfiguration: dict[str, Any],
    ) -> dict[str, Any]: ...


def make_client() -> RetrieveClient:
    config = Config(retries={"mode": "adaptive", "total_max_attempts": 8})
    return cast("RetrieveClient", boto3.client("bedrock-agent-runtime", config=config))


class Hit(Frozen):
    chunk_id: str
    doc_id: str
    score: float
    metadata: dict[str, str]  # our sidecar's attributes (the KB's own x-amz-* keys dropped)
    text: str = ""  # the chunk; never printed by the probe or spot-check reports


def retrieve(
    client: RetrieveClient,
    kb_id: str,
    query: str,
    *,
    filter: Filter | None = None,
    n: int = 10,
    search_type: SearchType | None = None,
) -> list[Hit]:
    """Top-n chunks for the query, with their text and metadata."""
    search: dict[str, Any] = {"numberOfResults": n}
    if filter is not None:
        search["filter"] = filter
    if search_type is not None:
        search["overrideSearchType"] = search_type
    response = client.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={"vectorSearchConfiguration": search},
    )
    hits: list[Hit] = []
    for r in response["retrievalResults"]:
        meta = {k: str(v) for k, v in r["metadata"].items() if not k.startswith("x-amz-")}
        hits.append(
            Hit(
                chunk_id=meta["chunk_id"],
                doc_id=meta["doc_id"],
                score=r["score"],
                metadata=meta,
                text=r.get("content", {}).get("text", ""),
            )
        )
    return hits
