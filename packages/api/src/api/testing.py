"""A fake Haiku for the summarizer. Imported by tests; never by production code."""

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

DOC = re.compile(r'<document id="([^"]+)">')
ALLOWED = re.compile(r"Document ids you may cite: (.*)")


class Call(NamedTuple):
    schema: str  # the output model's name: DocClaims (map) or Summary (reduce)
    system: str
    prompt: str


class FakeLlm:
    """Answers map calls with one claim per document ("claim from <doc_id>") and the reduce
    call with one claim per allowed id, citing it. `also_cite` is added to every reduce
    claim's citations, to play a model that cites a document it was never shown. Thread-safe:
    the map calls run in parallel."""

    def __init__(self, also_cite: tuple[str, ...] = ()) -> None:
        self.also_cite = also_cite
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
            out = DocClaims(claims=[f"claim from {doc_id}"]).model_dump_json()
        else:
            match = ALLOWED.search(prompt)
            assert match is not None
            ids = match.group(1).split(", ")
            claims = [Claim(claim=f"merged {d}", doc_ids=[d, *self.also_cite]) for d in ids]
            out = Summary(claims=claims).model_dump_json()
        return make_response(out)

    def map_prompts(self) -> list[str]:
        return [c.prompt for c in self.calls if c.schema == DocClaims.__name__]
