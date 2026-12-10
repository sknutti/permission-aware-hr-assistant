"""Traces in a local DuckDB file: every span of a run, with an allow-list of attributes.

The allow-list keeps ids, names, status, tokens and times. It drops every span event and
every other attribute: Strands puts prompts, tool results and answers there, and a trace file
that held them would be a copy of HR content that no permission check guards.

One process writes at a time (DuckDB's lock). For local runs only: a deployed agent would use
a standard OTLP exporter, and only `record` would change.
"""

import json
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, NamedTuple, override

import duckdb
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

from agent.budget import usd

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from pathlib import Path

    from opentelemetry.sdk.trace import ReadableSpan

KEEP = frozenset(
    {
        "gen_ai.agent.name",
        "gen_ai.operation.name",
        "gen_ai.request.model",
        "gen_ai.system",
        "gen_ai.tool.call.id",
        "gen_ai.tool.name",
        "gen_ai.tool.status",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "event_loop.cycle_id",
    }
)

SCHEMA = """
create table if not exists spans (
    trace_id varchar, span_id varchar, parent_id varchar, name varchar,
    start_ns bigint, end_ns bigint, status varchar, status_message varchar, attributes json
)"""


class DuckDBExporter(SpanExporter):
    """Writes each finished span as a row of `spans`, keeping only the KEEP attributes."""

    def __init__(self, path: Path) -> None:
        self.db = duckdb.connect(str(path))
        self.db.execute(SCHEMA)
        self._lock = threading.Lock()  # spans end on several threads (the map calls)

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = [
            (
                f"{s.context.trace_id:032x}",
                f"{s.context.span_id:016x}",
                f"{s.parent.span_id:016x}" if s.parent else None,
                s.name,
                s.start_time,
                s.end_time,
                s.status.status_code.name,
                s.status.description,
                json.dumps({k: v for k, v in (s.attributes or {}).items() if k in KEEP}),
            )
            for s in spans
            if s.context is not None
        ]
        with self._lock:
            self.db.executemany("insert into spans values (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        return SpanExportResult.SUCCESS

    @override
    def shutdown(self) -> None:
        with self._lock:
            self.db.close()


class _Switch(SpanExporter):
    """The one exporter the global provider has: it forwards to the file `record` opened, or
    drops spans when none is open. OTel allows one global provider, set once, so the file
    changes here and not there."""

    def __init__(self) -> None:
        self.target: SpanExporter | None = None

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        target = self.target
        return target.export(spans) if target is not None else SpanExportResult.SUCCESS


_SWITCH = _Switch()
_installed = threading.Lock()
_provider: list[TracerProvider] = []


def install() -> None:
    """Set the global tracer provider, once. Strands' tracer reads it through OTel's proxy,
    so this may run after the first agent is built. SimpleSpanProcessor writes each span as
    it ends: a crash loses no buffered spans."""
    with _installed:
        if not _provider:
            provider = TracerProvider()
            provider.add_span_processor(SimpleSpanProcessor(_SWITCH))
            trace.set_tracer_provider(provider)
            _provider.append(provider)


@contextmanager
def record(path: Path) -> Generator[None]:
    """Write the spans that end inside this block to the DuckDB file at path."""
    install()
    exporter = DuckDBExporter(path)
    _SWITCH.target = exporter
    try:
        yield
    finally:
        _SWITCH.target = None
        exporter.shutdown()


class RunCost(NamedTuple):
    trace_id: str
    input_tokens: int
    output_tokens: int
    usd: float


COST_SQL = """
select trace_id,
       sum(cast(attributes->>'gen_ai.usage.input_tokens' as bigint)),
       sum(cast(attributes->>'gen_ai.usage.output_tokens' as bigint))
from spans
where name = 'chat'
group by trace_id
order by min(start_ns)
"""


def run_costs(path: Path) -> list[RunCost]:
    """Each run's tokens and cost, oldest first, from its `chat` spans: the agent's model
    calls and the summary pipeline's. Not the agent span's totals, which would count the
    agent's calls twice."""
    with duckdb.connect(str(path), read_only=True) as db:
        rows = db.execute(COST_SQL).fetchall()
    return [RunCost(str(t), int(i), int(o), usd(int(i), int(o))) for t, i, o in rows]
