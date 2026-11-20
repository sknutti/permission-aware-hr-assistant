# pyright: reportUnnecessaryTypeIgnoreComment=true
import json

def a(raw: str) -> str:
    return json.loads(raw)  # type: ignore                        # 1 ty-only error, bare type: ignore

b = []  # type: ignore                                            # 2 pyright-only error, bare type: ignore

def c(raw: str) -> str:
    return json.loads(raw)  # pyright: ignore[reportReturnType]   # 3 ty error under a pyright comment

d = 1  # type: ignore                                             # 4 nothing to suppress
e = 1  # pyright: ignore[reportUnknownVariableType]               # 5 nothing to suppress
