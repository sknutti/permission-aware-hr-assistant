"""POST /summaries/{employee_id}: may the caller ask, and what may the answer draw on?

1. The caller is the verified JWT subject (api.identity), never a field in the request.
2. OpenFGA `can_summarize`: the employee, their manager chain and their HR partner may ask.
   Anyone else gets 403, before any retrieval. An unknown employee id also gets 403, so the
   API never reveals who exists.
3. The permission-aware retriever (filter before, check after), narrowed to documents about
   that employee.

Today the response carries the citations only. The cited summary is Week 4, Tuesday.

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
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Request, status
from pydantic import BaseModel, Field

from api.identity import EMPLOYEE_ID, event_field, verified_caller
from authz.fga import can_summarize, connect
from retrieval.kb import make_client
from retrieval.secure import secure_retrieve

if TYPE_CHECKING:
    from openfga_sdk.sync import OpenFgaClient

    from retrieval.kb import RetrieveClient

log = logging.getLogger("api")

DEFAULT_QUESTION = "What are this person's strengths and areas to develop?"

app = FastAPI(title="Permission-aware HR assistant")


class SummaryRequest(BaseModel):
    question: str = Field(default=DEFAULT_QUESTION, min_length=1, max_length=500)


class Citation(BaseModel):
    doc_id: str
    chunk_id: str
    score: float


class SummaryResponse(BaseModel):
    employee_id: str
    citations: list[Citation]


# --- Dependencies: one client each per process, configured from the environment. Tests
# override them with app.dependency_overrides.


@cache
def fga_client() -> OpenFgaClient:
    """OpenFGA, pointed at the store and model the deployment loaded."""
    client = connect(os.environ.get("OPENFGA_API_URL", "http://localhost:8080"))
    client.set_store_id(os.environ["OPENFGA_STORE_ID"])  # pyright: ignore[reportUnknownMemberType]
    client.set_authorization_model_id(  # pyright: ignore[reportUnknownMemberType]
        os.environ["OPENFGA_MODEL_ID"]
    )
    return client


@cache
def kb_client() -> RetrieveClient:
    return make_client()


def kb_id() -> str:
    return os.environ["KB_ID"]


def request_id(request: Request) -> str:
    """API Gateway's request id when there is one, so app logs join its access logs."""
    rid = event_field(request, "requestContext", "requestId")
    return rid if isinstance(rid, str) else str(uuid.uuid4())


Caller = Annotated[str, Depends(verified_caller)]
Fga = Annotated["OpenFgaClient", Depends(fga_client)]
Kb = Annotated["RetrieveClient", Depends(kb_client)]
KbId = Annotated[str, Depends(kb_id)]
RequestId = Annotated[str, Depends(request_id)]
EmployeeId = Annotated[str, Path(pattern=f"^{EMPLOYEE_ID.pattern}$")]


@app.post("/summaries/{employee_id}")
def summarize(
    employee_id: EmployeeId,
    caller: Caller,
    fga: Fga,
    kb: Kb,
    kb_id: KbId,
    rid: RequestId,
    body: SummaryRequest | None = None,
) -> SummaryResponse:
    question = (body or SummaryRequest()).question
    record: dict[str, object] = {
        "request_id": rid,
        "caller": caller,
        "employee_id": employee_id,
        "question_chars": len(question),
        "question_sha256": hashlib.sha256(question.encode()).hexdigest()[:16],
    }
    if not can_summarize(fga, caller, employee_id):
        log.info(json.dumps(record | {"decision": "deny"}))
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not allowed")
    result = secure_retrieve(kb, kb_id, fga, caller, question, subject_id=employee_id)
    record |= {
        "decision": "allow",
        "visible_docs": result.visible_docs,
        "retrieve_calls": result.retrieve_calls,
        "cited_doc_ids": sorted({h.doc_id for h in result.hits}),
        "denied_doc_ids": sorted({h.doc_id for h in result.denied}),
    }
    log.log(logging.WARNING if result.denied else logging.INFO, json.dumps(record))
    return SummaryResponse(
        employee_id=employee_id,
        citations=[
            Citation(doc_id=h.doc_id, chunk_id=h.chunk_id, score=h.score) for h in result.hits
        ],
    )
