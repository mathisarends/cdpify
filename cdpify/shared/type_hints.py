import logging
import sys
from dataclasses import fields, is_dataclass
from types import UnionType
from typing import Any, TypeAliasType, Union, get_args, get_origin, get_type_hints

logger = logging.getLogger(__name__)


def resolve_field_types(model_type: type) -> dict[str, Any]:
    try:
        return get_type_hints(model_type)
    except Exception:  # noqa: BLE001 -- One broken annotation must not hide the others.
        return _resolve_each_field_type(model_type)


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


def _resolve_each_field_type(model_type: type) -> dict[str, Any]:
    module = sys.modules.get(model_type.__module__)
    globalns = getattr(module, "__dict__", {}) if module else {}
    resolved: dict[str, Any] = {}

    for model_field in fields(model_type):
        annotation = model_type.__annotations__.get(model_field.name, model_field.type)
        if not isinstance(annotation, str):
            resolved[model_field.name] = annotation
            continue
        try:
            resolved[model_field.name] = eval(annotation, globalns)
        except Exception as error:  # noqa: BLE001 -- User annotations can raise anything.
            logger.warning(
                "Cannot resolve type %r of %s.%s (%s); nested values stay raw",
                annotation,
                model_type.__qualname__,
                model_field.name,
                error,
            )
            resolved[model_field.name] = Any

    return resolved
