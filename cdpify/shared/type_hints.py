import logging
import sys
from dataclasses import Field, dataclass, fields, is_dataclass
from types import UnionType
from typing import Any, TypeAliasType, Union, get_args, get_origin, get_type_hints

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ResolvedField:
    field: Field[Any]
    annotation: Any


def resolve_fields(model_type: type) -> list[ResolvedField]:
    model_fields = fields(model_type)
    try:
        hints = get_type_hints(model_type)
    except Exception:  # noqa: BLE001 -- One broken annotation must not hide the others.
        return [
            ResolvedField(model_field, _resolve_annotation(model_type, model_field))
            for model_field in model_fields
        ]
    return [
        ResolvedField(model_field, hints.get(model_field.name, Any))
        for model_field in model_fields
    ]


def is_any(annotation: Any) -> bool:
    if annotation is Any:
        return True
    if isinstance(annotation, TypeAliasType):
        return is_any(annotation.__value__)
    return get_origin(annotation) in (Union, UnionType) and any(
        is_any(arg) for arg in get_args(annotation)
    )


def is_dataclass_type(annotation: Any) -> bool:
    try:
        return isinstance(annotation, type) and is_dataclass(annotation)
    except TypeError:
        return False


def _resolve_annotation(model_type: type, model_field: Field[Any]) -> Any:
    annotation = model_type.__annotations__.get(model_field.name, model_field.type)
    if not isinstance(annotation, str):
        return annotation
    module = sys.modules.get(model_type.__module__)
    globalns = getattr(module, "__dict__", {}) if module else {}
    try:
        return eval(annotation, globalns)
    except Exception as error:  # noqa: BLE001 -- User annotations can raise anything.
        logger.warning(
            "Cannot resolve type %r of %s.%s (%s); nested values stay raw",
            annotation,
            model_type.__qualname__,
            model_field.name,
            error,
        )
        return Any
