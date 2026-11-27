"""Which RetrievalFilter operators a KB on S3 Vectors really applies, and whether HYBRID works.

An unsupported operator may be ignored rather than rejected, which for an ACL filter is a silent
leak. So every case checks each returned chunk against the filter's meaning (kb.matches) and,
for the exact filter, against the access oracle:

    applied   hits came back and every one satisfies the filter
    ignored   some hit violates the filter: the KB did not apply it
    empty     no hits (inconclusive)
    error     the KB refused the request
    incomplete  (exact filter) fewer hits than the caller may see, yet under the result cap

Prints ids and metadata only; no chunk text leaves the KB.
"""

from typing import TYPE_CHECKING, Literal

from botocore.exceptions import ClientError

from hr_synth.models import Frozen
from hr_synth.oracle import allowed
from retrieval.filters import access_scope
from retrieval.kb import (
    MAX_RESULTS,
    Filter,
    and_all,
    equals,
    exact_filter,
    in_,
    matches,
    or_all,
    retrieve,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from hr_synth.corpus import Acl
    from hr_synth.models import Employee, Org
    from retrieval.gold import GoldQuery
    from retrieval.kb import Hit, RetrieveClient

type Status = Literal["applied", "ignored", "incomplete", "empty", "error"]
PROBE_QUERY = "Who stays calm during incidents?"


class ProbeResult(Frozen):
    case: str
    hits: int
    violations: int
    status: Status
    note: str = ""


def _satisfies(f: Filter) -> Callable[[Hit], bool]:
    return lambda h: matches(f, h.metadata)


def _allowed_for(org: Org, user: Employee, acls: Mapping[str, Acl]) -> Callable[[Hit], bool]:
    return lambda h: allowed(org, user, acls[h.doc_id])


def _status(hits: Sequence[Hit], ok: Callable[[Hit], bool]) -> tuple[int, Status]:
    bad = sum(not ok(h) for h in hits)
    return bad, "empty" if not hits else "ignored" if bad else "applied"


def _run(
    client: RetrieveClient, kb_id: str, case: str, query: str, f: Filter, ok: Callable[[Hit], bool]
) -> ProbeResult:
    try:
        hits = retrieve(client, kb_id, query, filter=f, n=MAX_RESULTS)
    except ClientError as e:
        return ProbeResult(case=case, hits=0, violations=0, status="error", note=str(e)[:160])
    bad, status = _status(hits, ok)
    return ProbeResult(case=case, hits=len(hits), violations=bad, status=status)


def operator_cases(baseline: Sequence[Hit]) -> list[tuple[str, Filter]]:
    """One case per operator, built from ids in the unfiltered results so each case can
    select something and visibly exclude something."""
    (a, b, *_) = [h.metadata for h in baseline]
    sa, sb = a["subject_employee_id"], b["subject_employee_id"]
    return [
        ("equals visibility=hr_only", equals("visibility", "hr_only")),
        (
            "notEquals visibility!=manager_chain",
            {"notEquals": {"key": "visibility", "value": "manager_chain"}},
        ),
        ("in doc_type in [goals, peer_feedback]", in_("doc_type", ["goals", "peer_feedback"])),
        (
            "notIn doc_type not in [review, one_on_one]",
            {"notIn": {"key": "doc_type", "value": ["review", "one_on_one"]}},
        ),
        (
            f"andAll doc_type=review and subject in [{sa}, {sb}]",
            and_all(
                equals("doc_type", "review"),
                in_("subject_employee_id", [sa, sb]),
            ),
        ),
        (
            f"orAll subject={sa} or author={b['author_id']}",
            or_all(
                equals("subject_employee_id", sa),
                equals("author_id", b["author_id"]),
            ),
        ),
        ("startsWith doc_id e04", {"startsWith": {"key": "doc_id", "value": "e04"}}),
        ("stringContains doc_id 'goals'", {"stringContains": {"key": "doc_id", "value": "goals"}}),
    ]


def probe_operators(client: RetrieveClient, kb_id: str) -> list[ProbeResult]:
    baseline = retrieve(client, kb_id, PROBE_QUERY, n=MAX_RESULTS)
    results = [
        ProbeResult(case="no filter (baseline)", hits=len(baseline), violations=0, status="applied")
    ]
    for case, f in operator_cases(baseline):
        results.append(_run(client, kb_id, case, PROBE_QUERY, f, _satisfies(f)))
    return results


def probe_exact(
    client: RetrieveClient,
    kb_id: str,
    org: Org,
    acls: Mapping[str, Acl],
    queries: Sequence[GoldQuery],
    chunk_doc_ids: Sequence[str],
) -> list[ProbeResult]:
    """The 5-clause exact filter, once per caller role: every hit must pass the oracle. The
    unfiltered run of the same query shows how many hits the filter had to remove. When fewer
    than MAX_RESULTS come back, they must be every chunk the caller may see (one doc id per
    chunk in chunk_doc_ids)."""
    by_id = org.by_id()
    results: list[ProbeResult] = []
    seen: set[str] = set()
    for role in dict.fromkeys(q.caller_role for q in queries):
        # A different caller for each role, so no scope is tested twice.
        q = next(q for q in queries if q.caller_role == role and q.caller_id not in seen)
        seen.add(q.caller_id)
        ok = _allowed_for(org, by_id[q.caller_id], acls)
        f = exact_filter(access_scope(org, q.caller_id))
        clauses = len(f["orAll"]) if "orAll" in f else 1
        open_hits = retrieve(client, kb_id, q.query, n=MAX_RESULTS)
        denied_open = sum(not ok(h) for h in open_hits)
        r = _run(client, kb_id, f"exact, {role} {q.caller_id} ({clauses} clauses)", q.query, f, ok)
        note = f"{q.query_id}; unfiltered: {denied_open}/{len(open_hits)} denied"
        if r.status == "applied" and r.hits < MAX_RESULTS:
            visible = sum(allowed(org, by_id[q.caller_id], acls[d]) for d in chunk_doc_ids)
            if r.hits == visible:
                note += f"; all {visible} visible chunks returned"
            else:
                r = r.model_copy(update={"status": "incomplete"})
                note += f"; {r.hits} of {visible} visible chunks returned"
        results.append(r.model_copy(update={"note": note}))
    return results


def probe_hybrid(client: RetrieveClient, kb_id: str) -> ProbeResult:
    """overrideSearchType HYBRID: refused, or silently the same as SEMANTIC?"""
    semantic = retrieve(client, kb_id, PROBE_QUERY, n=10, search_type="SEMANTIC")
    try:
        hybrid = retrieve(client, kb_id, PROBE_QUERY, n=10, search_type="HYBRID")
    except ClientError as e:
        return ProbeResult(
            case="overrideSearchType HYBRID",
            hits=0,
            violations=0,
            status="error",
            note=str(e)[:160],
        )
    same = [h.chunk_id for h in hybrid] == [h.chunk_id for h in semantic]
    note = "same ranking as SEMANTIC" if same else "differs from SEMANTIC"
    return ProbeResult(
        case="overrideSearchType HYBRID",
        hits=len(hybrid),
        violations=0,
        status="applied",
        note=note,
    )


def markdown(results: Sequence[ProbeResult]) -> str:
    lines = ["| case | hits | violations | status | note |", "|---|---:|---:|---|---|"]
    lines += [f"| {r.case} | {r.hits} | {r.violations} | {r.status} | {r.note} |" for r in results]
    return "\n".join(lines)
