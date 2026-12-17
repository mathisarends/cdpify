import logging
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import MISSING, dataclass, fields, is_dataclass
from enum import StrEnum
from functools import cache
from types import MappingProxyType, UnionType
from typing import Any, TypeAliasType, Union, get_args, get_origin

from .error import CDPDecodeError
from .shared.type_hints import is_any, is_dataclass_type, resolve_field_types
from .unset import UNSET

logger = logging.getLogger(__name__)

_CDP_ENABLED_METADATA_KEY = "cdp"
_CDP_NAME_METADATA_KEY = "cdp_name"
_strict_decoding: ContextVar[bool] = ContextVar("cdpify_strict_decoding", default=True)

_PresentValueDecoder = Callable[[Any], Any]


@dataclass(frozen=True, slots=True)
class _FieldPlan:
    name: str
    cdp_name: str
    decoder: _PresentValueDecoder | None
    init: bool
    required: bool
    wire_enabled: bool
    omit_none: bool


@dataclass(frozen=True, slots=True)
class _ModelPlan:
    fields: tuple[_FieldPlan, ...]
    decodable_fields: Mapping[str, _FieldPlan]
    required_names: frozenset[str]


def encode_cdp(model: Any) -> dict[str, Any]:
    """Serialize a generated CDP dataclass to its wire representation."""
    plan = _compile_model(type(model))
    encoded: dict[str, Any] = {}

    for model_field in plan.fields:
        if not model_field.wire_enabled:
            continue

        value = getattr(model, model_field.name)
        if value is not UNSET and (value is not None or not model_field.omit_none):
            encoded[model_field.cdp_name] = _encode_value(value)

    return encoded


def decode_cdp[T](
    model_type: type[T],
    data: Mapping[str, Any],
    *,
    strict: bool = True,
) -> T:
    """Construct a CDP dataclass, rejecting missing required fields by default.

    ``strict=False`` fills missing required fields with None and logs a warning,
    including in nested models. Extra wire fields are always ignored. This is
    structural decoding, not validation of primitive values against a schema.
    """
    token = _strict_decoding.set(strict)
    try:
        return _decode_model(model_type, data)
    finally:
        _strict_decoding.reset(token)


def _decode_model[T](model_type: type[T], data: Mapping[str, Any]) -> T:
    plan = _compile_model(model_type)
    values: dict[str, Any] = {}

    for cdp_name, value in data.items():
        model_field = plan.decodable_fields.get(cdp_name)
        if model_field is None:
            continue
        if value is not None and model_field.decoder is not None:
            try:
                value = model_field.decoder(value)
            except CDPDecodeError as error:
                raise error._prepend(cdp_name) from error
        values[model_field.name] = value

    if not values.keys() >= plan.required_names:
        missing = [
            model_field.name
            for model_field in plan.fields
            if model_field.name in plan.required_names
            and model_field.name not in values
        ]
        if _strict_decoding.get():
            raise CDPDecodeError(model_type, tuple(missing))
        logger.warning(
            "CDP spec mismatch for %s. Missing fields: %s. Data keys: %s",
            model_type.__name__,
            missing,
            list(data.keys()),
        )
        values.update(dict.fromkeys(missing))

    return model_type(**values)


@cache
def _compile_model(model_type: type) -> _ModelPlan:
    if not is_dataclass(model_type):
        raise TypeError(f"Expected a dataclass type, got {model_type!r}")

    resolved_types = resolve_field_types(model_type)
    field_plans = tuple(
        _FieldPlan(
            name=model_field.name,
            cdp_name=model_field.metadata.get(_CDP_NAME_METADATA_KEY, model_field.name),
            decoder=_build_decoder(resolved_types.get(model_field.name, Any)),
            init=model_field.init,
            required=(
                model_field.default is MISSING
                and model_field.default_factory is MISSING
            ),
            wire_enabled=model_field.metadata.get(_CDP_ENABLED_METADATA_KEY, True),
            omit_none=not is_any(resolved_types.get(model_field.name, Any)),
        )
        for model_field in fields(model_type)
    )
    decodable_fields = {
        field_plan.cdp_name: field_plan
        for field_plan in field_plans
        if field_plan.wire_enabled and field_plan.init
    }
    return _ModelPlan(
        fields=field_plans,
        decodable_fields=MappingProxyType(decodable_fields),
        required_names=frozenset(
            field_plan.name
            for field_plan in field_plans
            if field_plan.init and field_plan.required
        ),
    )


def _encode_value(value: Any) -> Any:
    if value is UNSET:
        raise TypeError("UNSET is only valid for omitted fields")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return encode_cdp(value)
    if isinstance(value, (list, tuple)):
        return [_encode_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode_value(item) for key, item in value.items()}
    return value


def _build_decoder(field_type: Any) -> _PresentValueDecoder | None:
    if field_type is Any:
        return None
    if isinstance(field_type, TypeAliasType):
        return _build_decoder(field_type.__value__)

    origin = get_origin(field_type)
    args = get_args(field_type)

    if origin in (Union, UnionType):
        candidates = [arg for arg in args if arg is not type(None)]
        if len(candidates) == 1:
            return _build_decoder(candidates[0])
        model_type = next(filter(is_dataclass_type, candidates), None)
        return None if model_type is None else _lazy_model_decoder(model_type)

    if origin is list and args:
        item_decoder = _build_decoder(args[0])
        return None if item_decoder is None else _list_decoder(item_decoder)

    if origin is dict and len(args) == 2:
        item_decoder = _build_decoder(args[1])
        return None if item_decoder is None else _dict_decoder(item_decoder)

    if is_dataclass_type(field_type):
        return _lazy_model_decoder(field_type)

    if isinstance(field_type, type) and issubclass(field_type, StrEnum):
        return _enum_decoder(field_type)

    return None


def _list_decoder(item_decoder: _PresentValueDecoder) -> _PresentValueDecoder:
    def decode(values: list[Any]) -> list[Any]:
        decoded = []
        for item in values:
            decoded.append(None if item is None else item_decoder(item))
        return decoded

    return decode


def _dict_decoder(item_decoder: _PresentValueDecoder) -> _PresentValueDecoder:
    def decode(values: dict[str, Any]) -> dict[str, Any]:
        decoded = {}
        for key, item in values.items():
            decoded[key] = None if item is None else item_decoder(item)
        return decoded

    return decode


class _KnownEnumMembers(dict[str, StrEnum]):
    def __init__(self, enum_type: type[StrEnum]) -> None:
        super().__init__(
            (member.value, member) for member in enum_type.__members__.values()
        )
        self._enum_type = enum_type

    def __missing__(self, unknown_value: str) -> StrEnum:
        return self._enum_type(unknown_value)


@cache
def _enum_decoder(enum_type: type[StrEnum]) -> Callable[[str], StrEnum]:
    return _KnownEnumMembers(enum_type).__getitem__


def _lazy_model_decoder(model_type: type) -> _PresentValueDecoder:
    def decode(value: Any) -> Any:
        return _decode_model(model_type, value) if isinstance(value, dict) else value

    return decode
