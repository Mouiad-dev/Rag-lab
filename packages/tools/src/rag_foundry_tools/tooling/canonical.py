"""Deterministic JSON encodings used to pin schemas and bind approvals."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from rag_foundry_tools.tooling.errors import ToolError


def _check_args(value: Any) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise ToolError("tool_args_invalid")
        for item in value.values():
            if item is None or isinstance(item, (str, bool, int)):
                continue
            raise ToolError("tool_args_invalid")
        return
    raise ToolError("tool_args_invalid")


def canonical_args(args: Mapping[str, Any]) -> bytes:
    if not isinstance(args, Mapping):
        raise ToolError("tool_args_invalid")
    _check_args(args)
    try:
        encoded = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return encoded.encode("ascii")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ToolError("tool_args_invalid") from exc


def args_sha256(args: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_args(args)).hexdigest()


def schema_sha256(schema: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ToolError("tool_args_invalid") from exc
