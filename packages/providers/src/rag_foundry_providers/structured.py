"""Small, dependency-free validator for the supported structured-output schema subset.

The subset is the intersection every structured adapter can honor (the strictest is Anthropic's native
`output_config.format`, https://platform.claude.com/docs/en/build-with-claude/structured-outputs):
types object/array/string/number/integer/boolean/null, `properties`, `required`, `items`, `enum`,
`minItems` of 0 or 1, and `additionalProperties: false`. Every object must be closed and list every
property in `required`. Numeric and length bounds, `maxItems`, `$ref`, `oneOf` and the rest are refused.
"""

from __future__ import annotations

import math
from typing import Any

_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}
_KEYS = {"type", "properties", "required", "items", "enum", "minItems", "additionalProperties"}


def check_schema_subset(schema: Any) -> None:
    """Raise ValueError unless schema uses only the deliberately small supported subset."""
    if not isinstance(schema, dict) or set(schema) - _KEYS:
        raise ValueError("unsupported schema")
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in _TYPES:
        raise ValueError("unsupported schema type")
    if "enum" in schema and not isinstance(schema["enum"], list):
        raise ValueError("invalid enum")
    if "minItems" in schema and (
        isinstance(schema["minItems"], bool)
        or not isinstance(schema["minItems"], int)
        or schema["minItems"] not in (0, 1)
    ):
        raise ValueError("minItems must be 0 or 1")
    if "additionalProperties" in schema and schema["additionalProperties"] is not False:
        raise ValueError("additionalProperties must be false")
    if kind == "object":
        props = schema.get("properties", {})
        req = schema.get("required", [])
        if schema.get("additionalProperties") is not False:
            raise ValueError("objects must set additionalProperties to false")
        if not isinstance(props, dict) or not all(isinstance(k, str) for k in props):
            raise ValueError("invalid properties")
        if not isinstance(req, list) or not all(isinstance(k, str) for k in req) or len(set(req)) != len(req):
            raise ValueError("invalid required")
        if set(req) != set(props):
            raise ValueError("required must list every property")
        for child in props.values():
            check_schema_subset(child)
    if kind == "array":
        if "items" not in schema:
            raise ValueError("array schema needs items")
        check_schema_subset(schema["items"])
    if "minItems" in schema and kind != "array":
        raise ValueError("schema keyword does not match type")
    if kind not in ("object", "array") and any(
        key in schema for key in ("properties", "required", "items", "additionalProperties")
    ):
        raise ValueError("schema keyword does not match type")


def validate_instance(schema: dict[str, Any], value: Any) -> bool:
    """Return whether value conforms to a schema previously checked by check_schema_subset."""
    kind = schema.get("type")
    type_ok = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }.get(kind)
    if type_ok is None or not type_ok(value):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if kind == "object":
        props = schema.get("properties", {})
        if any(key not in value for key in schema.get("required", [])):
            return False
        if any(key not in props for key in value):
            return False
        return all(validate_instance(props[key], item) for key, item in value.items())
    if kind == "array":
        if len(value) < schema.get("minItems", 0):
            return False
        return all(validate_instance(schema["items"], item) for item in value)
    return True


async def complete_structured_or_invalid(chat: Any, request: Any) -> Any:
    """Call ``chat.complete`` and turn a billed invalid structured reply into an empty ``ChatResult``.

    Features already treat an empty or unparsable reply as their own "invalid model output" path.
    Structured-output adapters raise ``invalid_structured_output`` instead; this keeps the feature's
    path and the billed usage. Errors without usage, and every other error, are re-raised unchanged.
    """
    from rag_foundry_providers.errors import ProviderCallError
    from rag_foundry_providers.messages import ChatResult

    try:
        return await chat.complete(request)
    except ProviderCallError as exc:
        if exc.reason != "invalid_structured_output" or exc.usage is None:
            raise
        return ChatResult(text="", structured=None, finish_reason="stop", usage=exc.usage)
