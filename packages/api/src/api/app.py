"""Two routes, both behind the verified caller.

GET /documents/{doc_id}: the source behind a citation. OpenFGA `viewer` decides before the
corpus is read; an unknown id gets the same 403 as a forbidden one.

POST /summaries/{employee_id}: may the caller ask, and what may the answer draw on?

1. The caller is the verified JWT subject (api.identity), never a field in the request.
2. OpenFGA `can_summarize`: the employee, their manager chain and their HR partner may ask.
   Anyone else gets 403, before any retrieval. An unknown employee id also gets 403, so the
   API never reveals who exists.
3. The permission-aware retriever (filter before, check after), narrowed to documents about
   that employee.
4. The cited summary (api.summary): one model call per document, one to merge, and a
   citation check in code. The model only ever sees chunks that passed step 3.

Logging follows docs/design.md: ids and counts, never document text; the question only as
its length and a hash. Any after-check denial is logged as a warning, because with a working
pre-filter there should be none.
"""

import hashlib
import json
import logging
import os
import uuid
from functools import cache
from pathlib import Path as FilePath
from typing import TYPE_CHECKING, Annotated

import boto3
from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response, status
from fastapi.responses import JSONResponse
from openfga_sdk.exceptions import ApiException
from pydantic import BaseModel, Field

from api.documents import CorpusDir, Documents
from api.identity import EMPLOYEE_ID, event_field, verified_caller
from api.summary import Claim
from api.summary import summarize as cited_summary
from authz.fga import API_URL, STORE_NAME, can_summarize, connect, list_summarizable, viewable
from authz.reconcile import find_store, latest_model
from hr_synth.bedrock import make_client as make_converse_client
from hr_synth.models import Org
from retrieval.kb import make_client
from retrieval.secure import secure_retrieve

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient

    from hr_synth.bedrock import ConverseClient
    from retrieval.kb import RetrieveClient

log = logging.getLogger("api")

DEFAULT_QUESTION = "What are this person's strengths and areas to develop?"

app = FastAPI(title="Permission-aware HR assistant")


class SummaryRequest(BaseModel):
    question: str = Field(default=DEFAULT_QUESTION, min_length=1, max_length=500)


class Person(BaseModel):
    id: str
    name: str
    title: str


class DocumentResponse(BaseModel):
    doc_id: str
    text: str  # the rendered Markdown, as written


class Citation(BaseModel):
    doc_id: str
    chunk_id: str
    score: float


class SummaryResponse(BaseModel):
    employee_id: str
    summary: list[Claim]  # plain-text claims, each citing documents in `citations`
    citations: list[Citation]  # the chunks the summary was drawn from
    flagged: list[str]  # documents found to hold instructions addressed to an AI


# --- Dependencies: one client each per process, configured from the environment. Tests
# override them with app.dependency_overrides.


def openfga_api_token() -> str:
    """The deployed OpenFGA server's preshared key, read from the SSM SecureString named in
    OPENFGA_API_TOKEN_PARAM (ADR-003). Kept out of the Lambda's environment, where anyone who
    may read the function's configuration would see it. Empty when unset: the local server."""
    param = os.environ.get("OPENFGA_API_TOKEN_PARAM", "")
    if param == "":
        return ""
    ssm = boto3.client("ssm")
    return str(ssm.get_parameter(Name=param, WithDecryption=True)["Parameter"]["Value"])


@cache
def fga_client() -> OpenFgaClient:
    """OpenFGA, pointed at the store `authz reconcile` keeps current, found by name (its id
    changes whenever the host restarts), and at that store's latest model. Both are read once
    per process. No store or no model raises, so the request fails with a 500: closed."""
    client = connect(os.environ.get("OPENFGA_API_URL", API_URL), openfga_api_token())
    name = os.environ.get("OPENFGA_STORE_NAME", STORE_NAME)
    store_id = find_store(client, name)
    if store_id is None:
        raise RuntimeError(f"no OpenFGA store named {name!r}; run `authz reconcile`")
    client.set_store_id(store_id)  # pyright: ignore[reportUnknownMemberType]
    latest = latest_model(client)
    if latest is None:
        raise RuntimeError(f"OpenFGA store {name!r} has no model; run `authz reconcile`")
    client.set_authorization_model_id(latest[0])  # pyright: ignore[reportUnknownMemberType]
    return client


# The errors OpenFGA returns once the cached ids no longer exist: the host restarted, its store
# came back under a new id, and this warm process still holds the old one.
STALE_STORE_CODES = frozenset(
    {"authorization_model_not_found", "latest_authorization_model_not_found", "store_id_not_found"}
)


@app.exception_handler(ApiException)
async def openfga_error(request: Request, exc: ApiException) -> Response:
    """A stale store: forget the cached client and answer 503, so the next request finds the
    store by name again. Nothing is retried within the request and nothing is shown: closed.
    Any other OpenFGA error stays a 500."""
    code = str(getattr(exc, "code", ""))  # unannotated in the SDK
    if code not in STALE_STORE_CODES:
        raise exc
    fga_client.cache_clear()
    log.warning(json.dumps({"event": "openfga_store_stale", "code": code}))
    return JSONResponse(
        {"detail": "authorization service restarting; retry"},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": "1"},
    )


@cache
def kb_client() -> RetrieveClient:
    return make_client()


@cache
def converse_client() -> ConverseClient:
    return make_converse_client()


@cache
def documents() -> Documents:
    return CorpusDir(FilePath(os.environ.get("CORPUS_DIR", "corpus/docs")))


@cache
def org() -> Org:
    """Names and titles for the suggestions. Never the access rules: OpenFGA holds those."""
    return Org.model_validate_json(
        FilePath(os.environ.get("ORG_FILE", "corpus/org.json")).read_text()
    )


def kb_id() -> str:
    return os.environ["KB_ID"]


def log_ids(request: Request) -> dict[str, str]:
    """The ids that start every log line. API Gateway's request id, when there is one, joins
    the access log. Lambda's request id, when Mangum passes the context, joins the START, END
    and REPORT lines: the only lines a timeout or a crash leaves."""
    rid = event_field(request, "requestContext", "requestId")
    ids = {"request_id": rid if isinstance(rid, str) else str(uuid.uuid4())}
    lambda_rid = getattr(request.scope.get("aws.context"), "aws_request_id", None)
    if isinstance(lambda_rid, str):
        ids["lambda_request_id"] = lambda_rid
    return ids


Caller = Annotated[str, Depends(verified_caller)]
Fga = Annotated["OpenFgaClient", Depends(fga_client)]
Kb = Annotated["RetrieveClient", Depends(kb_client)]
Llm = Annotated["ConverseClient", Depends(converse_client)]
KbId = Annotated[str, Depends(kb_id)]
LogIds = Annotated[dict[str, str], Depends(log_ids)]
EmployeeId = Annotated[str, Path(pattern=f"^{EMPLOYEE_ID.pattern}$")]
Docs = Annotated[Documents, Depends(documents)]
People = Annotated[Org, Depends(org)]
# Letters, digits, '_' and '-': no '.' or '/', so an id never names a path outside the corpus.
DocId = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]


@app.post("/summaries/{employee_id}")
def summarize(
    employee_id: EmployeeId,
    caller: Caller,
    fga: Fga,
    kb: Kb,
    kb_id: KbId,
    llm: Llm,
    ids: LogIds,
    body: SummaryRequest | None = None,
) -> SummaryResponse:
    question = (body or SummaryRequest()).question
    record: dict[str, object] = {
        **ids,
        "caller": caller,
        "employee_id": employee_id,
        "question_chars": len(question),
        "question_sha256": hashlib.sha256(question.encode()).hexdigest()[:16],
    }
    if not can_summarize(fga, caller, employee_id):
        log.info(json.dumps(record | {"decision": "deny"}))
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not allowed")
    # Header chunks give the summarizer nothing to cite: see evals/taxonomy.md.
    result = secure_retrieve(
        kb, kb_id, fga, caller, question, subject_id=employee_id, skip_headers=True
    )
    summary = cited_summary(llm, question, result.hits)
    record |= {
        "decision": "allow",
        "visible_docs": result.visible_docs,
        "retrieve_calls": result.retrieve_calls,
        "retrieved_doc_ids": sorted({h.doc_id for h in result.hits}),
        "denied_doc_ids": sorted({h.doc_id for h in result.denied}),
        "cited_doc_ids": sorted({d for c in summary.claims for d in c.doc_ids}),
        "model_calls": summary.model_calls,
        "dropped_citations": summary.dropped_citations,
        "dropped_claims": summary.dropped_claims,
        "added_claims": summary.added_claims,
        "flagged_doc_ids": summary.flagged,
    }
    # Each signal means something upstream misbehaved: a KB that ignored its filter or access
    # that changed mid-request, a model citing a document it was never shown, or a document
    # carrying instructions to an AI (a planted injection, until someone has looked).
    alarm = result.denied or summary.dropped_citations or summary.flagged
    log.log(logging.WARNING if alarm else logging.INFO, json.dumps(record))
    return SummaryResponse(
        employee_id=employee_id,
        summary=summary.claims,
        citations=[
            Citation(doc_id=h.doc_id, chunk_id=h.chunk_id, score=h.score) for h in result.hits
        ],
        flagged=summary.flagged,
    )


@app.get("/employees")
def summarizable(caller: Caller, fga: Fga, people: People, ids: LogIds) -> list[Person]:
    """Whom the caller may summarize, by id. Suggestions only: a summary request is checked on
    its own, and an id from anywhere else still gets its 403."""
    people_ids = list_summarizable(fga, caller)
    log.info(json.dumps(ids | {"caller": caller, "employees": len(people_ids)}))
    by_id = people.by_id()
    return [
        Person(id=i, name=by_id[i].name, title=by_id[i].title) for i in people_ids if i in by_id
    ]


@app.get("/documents/{doc_id}")
def read_document(
    doc_id: DocId, caller: Caller, fga: Fga, docs: Docs, ids: LogIds
) -> DocumentResponse:
    """The source behind a citation. OpenFGA's `viewer` decides, before the corpus is read, so
    an id the caller may not view gets the same 403 whether or not it exists. Logged as ids
    and the decision, never the text."""
    record = ids | {"caller": caller, "doc_id": doc_id}
    if doc_id not in viewable(fga, caller, [doc_id]):
        log.info(json.dumps(record | {"decision": "deny"}))
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not allowed")
    text = docs.read(doc_id)
    if text is None:  # in OpenFGA but not in the corpus: the caller may know it exists
        log.warning(json.dumps(record | {"decision": "not_found"}))
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such document")
    log.info(json.dumps(record | {"decision": "allow"}))
    return DocumentResponse(doc_id=doc_id, text=text)
