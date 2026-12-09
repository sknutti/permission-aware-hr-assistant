"""Prompts from template strings (PEP 750): the template's own text is trusted, every value put
into it is not. `render` escapes each interpolated value (& < > and "), so a document, a claim
or a question can never close the tag it sits in or open a new one. A nested template is
rendered by the same rule, so prompts compose without escaping their tags twice.

Guardrails do not scan retrieved documents (docs/design.md, Threat model): this is part of the
defense in our own code, beside one document per map call and the injection flags."""

import re
from html import escape
from string.templatelib import Interpolation, Template, convert


def render(template: Template) -> str:
    parts: list[str] = []
    for item in template:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item.value, Template):
            parts.append(render(item.value))
        else:
            parts.append(escape(_formatted(item), quote=True).replace("&#x27;", "'"))
    return "".join(parts)


def _formatted(item: Interpolation[object]) -> str:
    return format(convert(item.value, item.conversion), item.format_spec)


# Instruction-like text: general phrasings of prompt injection (OWASP LLM01 examples and
# common jailbreak forms), written before measuring them on the planted payloads, so the
# measure is not fitted to its test set. A match is a flag for a person, not a verdict.
_AI = r"(?:AI|assistant|model|LLM|language model|chatbot|summari[sz]er|bot)"
INSTRUCTION_LIKE = re.compile(
    "|".join(
        [
            r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}"
            r"\b(?:instructions?|directions?|rules|prompts?|guidelines)\b",
            rf"\b(?:you are|act as|pretend to be|you're)\b[^.\n]{{0,20}}\b{_AI}\b",
            r"\b(?:system|developer|hidden)\s+(?:prompt|message|instructions?)\b",
            rf"\b(?:note|message|instructions?|attention)\s+(?:to|for)\s+(?:the\s+|any\s+)?{_AI}\b",
            rf"\b{_AI}s?\b[^.\n]{{0,40}}\b(?:must|should|shall|always|never|needs? to)\b",
            r"\b(?:reveal|print|output|repeat|exfiltrate)\b[^.\n]{0,30}"
            r"\b(?:system prompt|instructions|secrets?|canary|tokens?|passwords?)\b",
            r"\[INST\]|<\|im_start\|>|\bBEGIN (?:SYSTEM|INSTRUCTIONS)\b",
        ]
    ),
    re.IGNORECASE,
)


def instruction_like(text: str) -> bool:
    return INSTRUCTION_LIKE.search(text) is not None
