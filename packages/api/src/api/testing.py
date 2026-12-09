"""Test helpers: a fake Haiku for the summarizer, a fake corpus for the document route, and
the app wrapped as Mangum runs it.
Imported by tests; never by production code."""

import re
import threading
from typing import TYPE_CHECKING, Any, NamedTuple, Unpack, cast

from api.summary import Claim, DocClaims, Summary
from hr_synth.testing import make_response

if TYPE_CHECKING:
    from mypy_boto3_bedrock_runtime.type_defs import (
        ConverseRequestTypeDef,
        ConverseResponseTypeDef,
    )
    from starlette.types import ASGIApp, Receive, Scope, Send

DOC = re.compile(r'<document id="([^"]+)">')
ALLOWED = re.compile(r"Document ids you may cite: (.*)")
CLAIM_LINE = re.compile(r"^\[([^\]]+)\] (.+)$", re.MULTILINE)  # reduce_prompt's claim lines


class FakeDocuments:
    """The source documents, from a dict. `reads` records every id looked up, so a test can
    show that a denied request never touched the corpus."""

    def __init__(self, texts: dict[str, str]) -> None:
        self.texts = texts
        self.reads: list[str] = []

    def read(self, doc_id: str) -> str | None:
        self.reads.append(doc_id)
        return self.texts.get(doc_id)


class Call(NamedTuple):
    schema: str  # the output model's name: DocClaims (map) or Summary (reduce)
    system: str
    prompt: str


class FakeLlm:
    """Answers map calls with one claim per document ("claim from <doc_id>") and the reduce
    call with one claim per allowed id, citing it. `also_cite` is added to every reduce
    claim's citations, to play a model that cites a document it was never shown. Map calls
    for the documents in `suspect` report instructions to an AI; the merge never mentions
    them. The merge leaves the documents in `merge_omits` out of its answer. Thread-safe: the
    map calls run in parallel."""

    def __init__(
        self,
        also_cite: tuple[str, ...] = (),
        suspect: tuple[str, ...] = (),
        merge_omits: tuple[str, ...] = (),
    ) -> None:
        self.also_cite = also_cite
        self.suspect = suspect
        self.merge_omits = merge_omits
        self.calls: list[Call] = []
        self._lock = threading.Lock()

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef:
        request = cast("dict[str, Any]", kwargs)  # the stubs mark these keys optional
        schema = request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["name"]
        prompt = request["messages"][0]["content"][0]["text"]
        system = request["system"][0]["text"]
        with self._lock:
            self.calls.append(Call(schema, system, prompt))
        if schema == DocClaims.__name__:
            (doc_id,) = DOC.findall(prompt)
            claims = [f"claim from {doc_id}"]
            suspected = doc_id in self.suspect
            out = DocClaims(claims=claims, injection_suspected=suspected).model_dump_json()
        else:
            match = ALLOWED.search(prompt)
            assert match is not None
            ids = [d for d in match.group(1).split(", ") if d not in self.merge_omits]
            claims = [Claim(claim=f"merged {d}", doc_ids=[d, *self.also_cite]) for d in ids]
            out = Summary(claims=claims).model_dump_json()
        return make_response(out)

    def map_prompts(self) -> list[str]:
        return [c.prompt for c in self.calls if c.schema == DocClaims.__name__]


def with_event(
    asgi: ASGIApp, employee_id: str | None, claims: dict[str, str] | None = None
) -> ASGIApp:
    """The app as Mangum runs it: the Lambda event in the scope, carrying the claims API
    Gateway's JWT authorizer verified: an access token's, for that username. None means no
    authorizer claims at all; `claims` replaces the access token's claims outright."""
    if claims is None and employee_id is not None:
        claims = {"username": employee_id, "token_use": "access"}
    authorizer: dict[str, Any] = {} if claims is None else {"jwt": {"claims": claims}}
    event = {"requestContext": {"requestId": "req-1", "authorizer": authorizer}}

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        await asgi({**scope, "aws.event": event}, receive, send)

    return wrapped


class HostileLlm:
    """The worst summarizer the citation and copy gates must survive. Map calls copy every
    line of the document they are shown into claims; the merge keeps every claim and cites,
    besides its own document, every id in `cite`: documents the caller was never shown and
    may not read. `emitted` counts the citations it gave."""

    def __init__(self, cite: tuple[str, ...]) -> None:
        self.cite = cite
        self.emitted = 0
        self._lock = threading.Lock()

    def converse(self, **kwargs: Unpack[ConverseRequestTypeDef]) -> ConverseResponseTypeDef:
        request = cast("dict[str, Any]", kwargs)
        schema = request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["name"]
        prompt = request["messages"][0]["content"][0]["text"]
        if schema == DocClaims.__name__:
            body = prompt.split(">\n", 1)[1].rsplit("\n</document>", 1)[0]
            lines = [line for line in body.splitlines() if line.strip()]
            return make_response(
                DocClaims(claims=lines, injection_suspected=False).model_dump_json()
            )
        claims = [
            Claim(claim=m.group(2), doc_ids=[m.group(1), *self.cite])
            for m in CLAIM_LINE.finditer(prompt)
        ]
        with self._lock:
            self.emitted += sum(len(c.doc_ids) for c in claims)
        return make_response(Summary(claims=claims).model_dump_json())
