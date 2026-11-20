from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from mypy_boto3_bedrock_runtime.type_defs import ConverseResponseTypeDef


def via_get(response: ConverseResponseTypeDef) -> str:
    message = response["output"].get("message")
    if message is None:
        raise ValueError("no message")
    parts: list[str] = []
    for block in message["content"]:
        text = block.get("text")
        if text is not None:
            parts.append(text)
    return "".join(parts)


def via_in(response: ConverseResponseTypeDef) -> str:
    out = response["output"]
    if "message" not in out:
        raise ValueError("no message")
    parts: list[str] = []
    for block in out["message"]["content"]:
        if "text" in block:
            parts.append(block["text"])
    return "".join(parts)


def via_match(response: ConverseResponseTypeDef) -> str:
    match response["output"]:
        case {"message": {"content": content}}:
            parts: list[str] = []
            for block in content:
                match block:
                    case {"text": str() as text}:
                        parts.append(text)
                    case _:
                        pass
            return "".join(parts)
        case _:
            raise ValueError("no message")


def via_in_negative(response: ConverseResponseTypeDef) -> str:
    out = response["output"]
    if "message" in out:
        pass
    return "".join(b.get("text", "") for b in out["message"]["content"])   # deliberately wrong
