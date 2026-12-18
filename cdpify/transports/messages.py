from typing import Any, NotRequired, TypedDict


class CommandMessage(TypedDict):
    id: int
    method: str
    params: dict[str, Any]
    sessionId: NotRequired[str]


class CommandErrorMessage(TypedDict, total=False):
    code: int
    message: str
    data: Any


class ReplyMessage(TypedDict):
    id: int
    result: NotRequired[dict[str, Any]]
    error: NotRequired[CommandErrorMessage]


class EventMessage(TypedDict):
    method: str
    params: NotRequired[dict[str, Any]]
    sessionId: NotRequired[str]
