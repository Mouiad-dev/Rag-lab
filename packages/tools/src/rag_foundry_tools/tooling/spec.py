"""Operator-controlled tool descriptors and pinned JSON Schema subset."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from rag_foundry_tools.tooling.canonical import schema_sha256
from rag_foundry_tools.tooling.errors import ToolError

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_ROOT_SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties"}
_PROPERTY_SCHEMA_KEYS = {"type", "enum", "maxLength", "minLength", "minimum", "maximum"}
_SCALAR_TYPES = {"string", "integer", "boolean", "null"}  # no "number": args reject floats
_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: type(v) is int,
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _validate_schema(schema: Any) -> None:
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        raise ToolError("tool_args_invalid")
    if schema.get("additionalProperties") is not False:
        raise ToolError("tool_args_invalid")
    if set(schema) - _ROOT_SCHEMA_KEYS:
        raise ToolError("tool_args_invalid")
    props = schema.get("properties")
    required = schema.get("required", [])
    if (
        not isinstance(props, Mapping)
        or not isinstance(required, list)
        or not all(isinstance(x, str) for x in required)
    ):
        raise ToolError("tool_args_invalid")
    if any(key not in props for key in required):
        raise ToolError("tool_args_invalid")
    for name, rule in props.items():
        if not isinstance(name, str) or not isinstance(rule, Mapping) or set(rule) - _PROPERTY_SCHEMA_KEYS:
            raise ToolError("tool_args_invalid")
        if not isinstance(rule.get("type"), str) or rule["type"] not in _SCALAR_TYPES:
            raise ToolError("tool_args_invalid")
        if "enum" in rule and (
            not isinstance(rule["enum"], list)
            or not rule["enum"]
            or not all(_TYPE_CHECKS[rule["type"]](item) for item in rule["enum"])
        ):
            raise ToolError("tool_args_invalid")
        for bound in ("maxLength", "minLength"):
            if bound in rule and (type(rule[bound]) is not int or rule[bound] < 0):
                raise ToolError("tool_args_invalid")
        for bound in ("minimum", "maximum"):
            if bound in rule and (isinstance(rule[bound], bool) or not isinstance(rule[bound], (int, float))):
                raise ToolError("tool_args_invalid")
        if "minimum" in rule and "maximum" in rule and rule["minimum"] > rule["maximum"]:
            raise ToolError("tool_args_invalid")


@dataclass(frozen=True)
class ToolDescriptor:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    input_schema_sha256: str
    read_only: bool
    timeout_s: float
    max_result_chars: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise ToolError("tool_args_invalid")
        if not isinstance(self.description, str) or not self.description.isascii() or len(self.description) > 160:
            raise ToolError("tool_args_invalid")
        _validate_schema(self.input_schema)
        if self.input_schema_sha256 != schema_sha256(self.input_schema):
            raise ToolError("tool_schema_changed")
        if type(self.read_only) is not bool:
            raise ToolError("tool_args_invalid")
        if (
            isinstance(self.timeout_s, bool)
            or not isinstance(self.timeout_s, (int, float))
            or not 0.5 <= self.timeout_s <= 30
        ):
            raise ToolError("tool_args_invalid")
        if type(self.max_result_chars) is not int or not 256 <= self.max_result_chars <= 20000:
            raise ToolError("tool_args_invalid")
