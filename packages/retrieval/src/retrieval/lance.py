"""Typed doors into LanceDB. Its create_table, add and search signatures include pandas and
numpy types that are Unknown under pyright strict; these Protocols state the shapes we use."""

from typing import TYPE_CHECKING, Literal, Protocol, cast

if TYPE_CHECKING:
    import pyarrow as pa
    from lancedb.db import DBConnection
    from lancedb.query import LanceQueryBuilder
    from lancedb.table import Table


class _CreatesTables(Protocol):
    def create_table(
        self, name: str, data: pa.Table, *, mode: Literal["create", "overwrite"] = "create"
    ) -> Table: ...


class _Searches(Protocol):
    def search(
        self,
        query: list[float] | str | None = None,
        *,
        query_type: Literal["vector", "fts", "hybrid"],
        fts_columns: str | None = None,
    ) -> LanceQueryBuilder: ...


class _Scans(Protocol):
    def search(self) -> LanceQueryBuilder: ...


class _HybridBuilder(Protocol):
    def vector(self, vector: list[float]) -> _HybridBuilder: ...
    def text(self, text: str) -> LanceQueryBuilder: ...


class _AddsRows(Protocol):
    def add(self, data: pa.Table) -> object: ...


def create_table(db: DBConnection, name: str, data: pa.Table, *, overwrite: bool = False) -> Table:
    mode: Literal["create", "overwrite"] = "overwrite" if overwrite else "create"
    return cast("_CreatesTables", db).create_table(name, data, mode=mode)


def append(table: Table, data: pa.Table) -> None:
    cast("_AddsRows", table).add(data)


def has_table(db: DBConnection, name: str) -> bool:
    return name in set(db.list_tables())


def vector_search(table: Table, vector: list[float]) -> LanceQueryBuilder:
    return cast("_Searches", table).search(vector, query_type="vector")


def text_search(table: Table, text: str, column: str) -> LanceQueryBuilder:
    return cast("_Searches", table).search(text, query_type="fts", fts_columns=column)


def hybrid_search(table: Table, vector: list[float], text: str, column: str) -> LanceQueryBuilder:
    """Vector + BM25, fused with reciprocal rank fusion (LanceDB's default hybrid reranker)."""
    builder = cast("_Searches", table).search(query_type="hybrid", fts_columns=column)
    return cast("_HybridBuilder", builder).vector(vector).text(text)


def scan(table: Table, where: str, limit: int) -> LanceQueryBuilder:
    """A filter-only query: no vector, no text."""
    return cast("_Scans", table).search().where(where).limit(limit)
