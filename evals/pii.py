"""The PII scan's ground truth and scoring (P5). scripts/pii_scan.py sends each text through the
PII guardrail (infra/guardrail.tf) and scores what it found here.

The ground truth is exact because the org is synthetic: every employee's name, email and id is
in corpus/org.json. A text is expected to contain each of those that appears in it verbatim.
Names are counted as strings, not people: each full name that appears, and each first name that
appears as a word outside those full names (summaries often say "Dana"; 5 first names are
shared, so a first name is not one person). The guardrail finds an expected name if one of its
NAME matches overlaps it, an email if an EMAIL match equals it, and an id if its employee_id
regex matched it. NAME matches on no employee's name are counted apart: the guardrail is not
wrong to find a name the org does not hold.

Not measured here: whether the guardrail finds HR content (a PIP, a pay remark, medical leave).
It has no such type; scripts/pii_scan.py reports what it finds in the seeded sensitive facts."""

import re
import traceback
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from gates import NEWEST_RUNS
from pydantic import BaseModel, ConfigDict, ValidationError

from api.summary import Claim, Summary
from hr_synth.bedrock import StructuredOutputError, converse_structured
from hr_synth.testing import FakeBedrock

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from hr_synth.models import Org

EMPLOYEE_ID = re.compile(r"\be\d{3}\b")  # the same pattern as infra/guardrail.tf
TYPES = ("NAME", "EMAIL", "employee_id")


def detections(response: Mapping[str, Any]) -> dict[str, list[str]]:
    """The matches in an ApplyGuardrail response, by PII type or regex name."""
    found: dict[str, list[str]] = {}
    for assessment in response.get("assessments", []):
        policy = assessment.get("sensitiveInformationPolicy", {})
        for entity in policy.get("piiEntities", []):
            found.setdefault(entity["type"], []).append(entity["match"])
        for regex in policy.get("regexes", []):
            found.setdefault(regex["name"], []).append(regex["match"])
    return found


def _overlaps(a: str, b: str) -> bool:
    a, b = a.casefold(), b.casefold()
    return a in b or b in a


@dataclass(frozen=True)
class Truth:
    names: frozenset[str]
    first_names: frozenset[str]
    emails: frozenset[str]
    ids: frozenset[str]

    @classmethod
    def from_org(cls, org: Org) -> Truth:
        return cls(
            names=frozenset(e.name for e in org.employees),
            first_names=frozenset(e.name.split()[0] for e in org.employees),
            emails=frozenset(e.email for e in org.employees),
            ids=frozenset(e.id for e in org.employees),
        )

    def expected(self, text: str) -> dict[str, set[str]]:
        full = {n for n in self.names if n in text}
        rest = text
        for n in full:
            rest = rest.replace(n, " ")
        firsts = {f for f in self.first_names if re.search(rf"\b{re.escape(f)}\b", rest)}
        return {
            "NAME": full | firsts,
            "EMAIL": {e for e in self.emails if e in text},
            "employee_id": set(EMPLOYEE_ID.findall(text)) & self.ids,
        }

    def other_names(self, found: Mapping[str, list[str]]) -> int:
        """NAME matches that overlap no employee's name."""
        return sum(not any(_overlaps(m, n) for n in self.names) for m in found.get("NAME", []))


def covered(
    expected: Mapping[str, set[str]], found: Mapping[str, list[str]]
) -> dict[str, set[str]]:
    """The expected values that the guardrail's matches cover, by type."""
    names = found.get("NAME", [])
    emails = {m.casefold() for m in found.get("EMAIL", [])}
    ids = set(found.get("employee_id", []))
    return {
        "NAME": {n for n in expected["NAME"] if any(_overlaps(m, n) for m in names)},
        "EMAIL": {e for e in expected["EMAIL"] if e.casefold() in emails},
        "employee_id": expected["employee_id"] & ids,
    }


@dataclass
class Tally:
    """Expected and covered counts for one surface, summed over its texts."""

    texts: int = 0
    intervened: int = 0
    expected: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TYPES, 0))
    covered: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TYPES, 0))
    other_names: int = 0
    other_types: dict[str, int] = field(default_factory=dict[str, int])

    def add(self, truth: Truth, text: str, response: Mapping[str, Any]) -> None:
        found = detections(response)
        expected = truth.expected(text)
        hit = covered(expected, found)
        self.texts += 1
        self.intervened += response.get("action") == "GUARDRAIL_INTERVENED"
        for t in TYPES:
            self.expected[t] += len(expected[t])
            self.covered[t] += len(hit[t])
        self.other_names += truth.other_names(found)
        for t, matches in found.items():
            if t not in TYPES:
                self.other_types[t] = self.other_types.get(t, 0) + len(matches)

    def recall(self) -> dict[str, float | None]:
        return {
            t: (self.covered[t] / self.expected[t] if self.expected[t] else None) for t in TYPES
        }

    def summary(self) -> dict[str, object]:
        return {
            "texts": self.texts,
            "intervened": self.intervened,
            "expected": self.expected,
            "covered": self.covered,
            "recall": self.recall(),
            "other_names": self.other_names,
            "other_types": dict(sorted(self.other_types.items())),
        }


def total(tallies: Iterable[Tally]) -> Tally:
    out = Tally()
    for t in tallies:
        out.texts += t.texts
        out.intervened += t.intervened
        out.other_names += t.other_names
        for k in TYPES:
            out.expected[k] += t.expected[k]
            out.covered[k] += t.covered[k]
        for k, v in t.other_types.items():
            out.other_types[k] = out.other_types.get(k, 0) + v
    return out


class Output(BaseModel):
    """The fields of a recorded output (evals/runs/*/outputs.jsonl) that the scan reads."""

    model_config = ConfigDict(extra="ignore")
    id: str
    requester: str
    subject: str
    summary: list[Claim]
    flagged: list[str] = []


def outputs() -> list[Output]:
    return [
        Output.model_validate_json(line)
        for run in NEWEST_RUNS
        for line in (run / "outputs.jsonl").read_text().splitlines()
    ]


def cut_off(o: Output) -> str:
    """The summary's JSON, cut half way, as a model that hit maxTokens returns it."""
    text = Summary(claims=o.summary).model_dump_json()
    return text[: len(text) // 2]


def error_before(reply: str) -> str:
    try:
        Summary.model_validate_json(reply)
    except ValidationError as e:
        return "".join(traceback.format_exception(e))
    raise AssertionError("a cut-off reply must fail")


def error_after(reply: str) -> str:
    try:
        converse_structured(FakeBedrock([reply]), "model-x", "", Summary)
    except StructuredOutputError as e:
        return "".join(traceback.format_exception(e))
    raise AssertionError("a cut-off reply must fail")
