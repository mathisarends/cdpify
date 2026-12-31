from typing import Any, NotRequired, TypedDict


class CommandMessage(TypedDict):
    id: int
    method: str
    # smelt: ignore[typing/untyped-dict-field] -- The CDP method decides the keys.
    params: dict[str, Any]
    sessionId: NotRequired[str]


class CommandErrorMessage(TypedDict, total=False):
    code: int
    message: str
    data: Any


class ReplyMessage(TypedDict):
    id: int
    # smelt: ignore[typing/untyped-dict-field] -- The CDP method decides the keys.
    result: NotRequired[dict[str, Any]]
    error: NotRequired[CommandErrorMessage]


class EventMessage(TypedDict):
    method: str
    # smelt: ignore[typing/untyped-dict-field] -- The CDP event decides the keys.
    params: NotRequired[dict[str, Any]]
    sessionId: NotRequired[str]
